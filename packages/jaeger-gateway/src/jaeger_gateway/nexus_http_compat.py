"""Compatibility HTTP handler & server primitives for legacy Nexus Screen & Droid bridge (:8799)."""

from __future__ import annotations

import hmac
import http.client
import io
import json
import os
import queue
import secrets
import subprocess
import sys
import threading
import time
import wave
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlparse

from .nexus_media_compat import serve_chat_media, serve_chat_upload, serve_range_file
import logging
logger = logging.getLogger(__name__)

KEEP = 10


class _NexusHTTPServer(ThreadingHTTPServer):
    request_queue_size = 128
    allow_reuse_address = True
    daemon_threads = True


def running_as_native_app() -> bool:
    return ".app/Contents/MacOS/" in str(Path(sys.executable))


def native_token_path() -> Path:
    state = Path(os.environ.get("JAEGER_STATE_DIR") or Path.home() / ".jaeger").expanduser()
    return state / "run/nexus-native.token"


def issue_native_token() -> str | None:
    if not running_as_native_app():
        return None
    token = secrets.token_urlsafe(32)
    path = native_token_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, token.encode("ascii"))
    finally:
        os.close(fd)
    os.chmod(path, 0o600)
    return token


def wav(pcm: bytes, rate: int = 16000) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return out.getvalue()


def build_nexus_handler(
    screen: Any,
    *,
    screen_dir_fn: Callable[[], Path],
    faces_file_fn: Callable[[str], Path | None],
    clean_transcript_fn: Callable[[str], str],
    spellcheck_check_fn: Callable[[str], dict[str, Any]],
    spellcheck_learn_fn: Callable[[str], dict[str, Any]],
) -> type[SimpleHTTPRequestHandler]:
    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *a: Any, **k: Any) -> None:
            super().__init__(*a, directory=str(screen_dir_fn()), **k)

        def log_message(self, *a: Any) -> None:
            pass

        def end_headers(self) -> None:
            if self.path.split("?")[0] in ("/", "/index.html"):
                self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            super().end_headers()

        def _json(self, data: Any, code: int = 200) -> None:
            body = json.dumps(data).encode()
            try:
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                logger.debug("Suppressed exception", exc_info=True)

        def _serve_chat_media(self, *, head_only: bool = False) -> None:
            serve_chat_media(self, screen, head_only=head_only)

        def do_HEAD(self) -> None:
            if urlparse(self.path).path.startswith("/agent/media/"):
                return self._serve_chat_media(head_only=True)
            super().do_HEAD()

        def do_GET(self) -> None:
            path = urlparse(self.path).path
            if path.startswith("/agent/media/"):
                return self._serve_chat_media(head_only=False)
            if path.startswith(("/workspace-api/", "/v1/")):
                return self.workspace_api()
            if path in ("/office", "/goals", "/feed", "/creator", "/youtube", "/studio", "/library", "/research",
                        "/characters", "/tools", "/skills", "/memory", "/integrations", "/models", "/settings"):
                self.path = "/workspace-bundle/index.html"
                return super().do_GET()
            if path == "/ui/config": return self._json(screen.live_config())
            if path == "/health": return self._json(screen.health())
            if path == "/api/modules": return self._json(screen.get_modules())
            if path == "/deck/state": return self._json(screen.deck_state())
            if path == "/deck/settings":
                return self._json({"ok": True, "native_deck": screen.native_deck.status() if screen.native_deck else {"owner": "none"}})
            if path == "/deck/wallpapers": return self._json(screen.list_wallpapers())
            if path.startswith("/deck/wallpaper-file/"):
                wfile = screen.resolve_wallpaper_file(unquote(path.removeprefix("/deck/wallpaper-file/")))
                if wfile is None:
                    return self._json({"error": "Wallpaper not found"}, 404)
                mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}.get(wfile.suffix.lower(), "application/octet-stream")
                data = wfile.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
                return
            if path == "/duplex/status": return self._json({"ok": True, **screen.host_duplex.status()})
            if path == "/duplex/devices":
                from jaeger_droid import list_coreaudio_devices
                return self._json(list_coreaudio_devices())
            if path == "/watch/processes":
                try:
                    from jaeger_droid import list_audio_playback_processes
                    return self._json({"ok": True, "processes": list_audio_playback_processes()})
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Handled exception", exc_info=True)
                    return self._json({"ok": False, "error": str(exc), "processes": []})
            if path == "/agent/events": return self._events()
            if path == "/agent/history":
                qs = parse_qs(urlparse(self.path).query)
                try:
                    before_id = int((qs.get("before_id") or [""])[0].strip())
                except ValueError:
                    return self._json({"ok": False, "error": "before_id integer required"}, 400)
                try:
                    return self._json(screen.bridge.history_page(before_id))
                except (RuntimeError, OSError, ValueError) as exc:
                    return self._json({"ok": False, "error": str(exc)}, 503)
            if path.startswith("/agent/upload/"):
                return serve_chat_upload(self, screen, path)
            if path == "/shell/status": return self._json(screen.actions.status())
            if path.startswith("/avatars/"):
                f = faces_file_fn(path)
                if f is None:
                    return self._json({"error": "No such file"}, 404)
                mime = {
                    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif",
                    ".mp4": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime", ".vrm": "model/gltf-binary", ".glb": "model/gltf-binary",
                }.get(f.suffix.lower(), "application/octet-stream")
                serve_range_file(self, f, mime, cache_control="max-age=3600")
                return
            if path == "/agent/live-metrics": return self._json(screen.live_metrics.snapshot(cancel_scope=screen.cancel_scope))
            if path == "/agent/voice/engines": return self._json(screen.voice_engines())
            sdir = screen_dir_fn()
            if path == "/favicon.ico":
                icon = sdir / "jaeger-mark.svg"
                if icon.is_file():
                    data = icon.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "image/svg+xml")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "public, max-age=86400")
                    self.end_headers()
                    self.wfile.write(data)
                else:
                    self.send_response(204)
                    self.end_headers()
                return
            if path == "/shell/pending":
                p, screen.pending = screen.pending, None
                return self._json({"destination": p})
            resource = (sdir / "workspace-bundle" / path.lstrip("/")).resolve()
            if (sdir / "workspace-bundle").resolve() in resource.parents and resource.is_file() and not (sdir / path.lstrip("/")).is_file():
                self.path = "/workspace-bundle" + self.path
            if not (sdir / "index.html").is_file():
                return self._json({"error": f"The screen is not built yet: {sdir}"}, 503)
            try:
                super().do_GET()
            except (BrokenPipeError, ConnectionResetError):
                logger.debug("Suppressed exception", exc_info=True)

        def _events(self) -> None:
            b = screen.bridge
            q = b.listen()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store, no-transform")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            try:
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
                    self.wfile.write(b"data: " + json.dumps(e, separators=(",", ":")).encode() + b"\n\n")
                    self.wfile.flush()
                    last_ping = time.monotonic()
            except OSError:
                logger.debug("Suppressed exception", exc_info=True)
            finally:
                b.unlisten(q)
            self.close_connection = True

        def workspace_api(self) -> None:
            host = self.headers.get("Host", "")
            origin = self.headers.get("Origin")
            allowed = {f"{h}:{self.server.server_port}" for h in ("localhost", "127.0.0.1")}
            origin_host = urlparse(origin).hostname if origin else None
            same_origin_local = host in allowed and (not origin or origin == f"http://{host}" or (origin_host or "").endswith(".ts.net"))
            if not same_origin_local or self.headers.get("Sec-Fetch-Site") == "cross-site" or (self.command not in ("GET", "HEAD") and not origin):
                return self._json({"error": "Same-origin workspace request required"}, 403)
            path = self.path.removeprefix("/workspace-api")
            if not (path.startswith("/v1/") or path == "/health"):
                return self._json({"error": "Unknown workspace route"}, 404)
            archive_request = path.startswith("/v1/conversation-archive/")
            if archive_request and (
                self.client_address[0] not in ("127.0.0.1", "::1")
                or origin not in (None, f"http://{host}")
                or self.headers.get("X-Jaeger-Import") != "1"
                or any(k in self.headers for k in ("Tailscale-User-Login", "Tailscale-User-Name", "Forwarded", "X-Forwarded-Host", "X-Forwarded-For"))
            ):
                return self._json({"error": "Import & Sync requires the local owner"}, 403)
            gw = urlparse(screen.bridge.gw.url)
            if archive_request and gw.hostname not in ("127.0.0.1", "localhost", "::1"):
                return self._json({"error": "Import & Sync will only send data to a local Gateway"}, 403)
            conn_type = http.client.HTTPSConnection if gw.scheme == "https" else http.client.HTTPConnection
            is_stream = path.startswith("/v1/droid/camera-stream") or path.endswith("/events")
            proxy_timeout = None if is_stream else (600 if path in ("/v1/models/pull", "/v1/models/eval", "/v1/models/roundtable") else 65)
            conn = conn_type(gw.hostname, gw.port, timeout=600 if archive_request else proxy_timeout)
            started = False
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 <= length <= (512 if archive_request else 40) * 1024 * 1024:
                    return self._json({"error": "Request too large"}, 413)
                headers = {k: self.headers[k] for k in ("Content-Type", "Accept", "Range", "Last-Event-ID") if k in self.headers}
                token = screen.bridge.gw._req("GET", "/health").get_header("Authorization")
                if token and not archive_request:
                    headers["Authorization"] = token
                if archive_request:
                    for key in ("X-Jaeger-Import", "X-Jaeger-Export-SHA256"):
                        if key in self.headers:
                            headers[key] = self.headers[key]
                    headers["Content-Length"] = str(length)

                    def upload_chunks():
                        rem = length
                        while rem:
                            chunk = self.rfile.read(min(rem, 256 * 1024))
                            if not chunk:
                                raise OSError("Incomplete archive upload")
                            rem -= len(chunk)
                            yield chunk

                    body = upload_chunks() if length else None
                else:
                    body = self.rfile.read(length) if length else None
                conn.request(self.command, path, body, headers)
                response = conn.getresponse()
                self.send_response(response.status)
                for k in ("Content-Type", "Content-Length", "Content-Range", "Cache-Control", "Content-Disposition", "X-Content-Type-Options"):
                    if response.getheader(k) is not None:
                        self.send_header(k, response.getheader(k))
                self.end_headers()
                started = True
                while chunk := response.read1(65536):
                    self.wfile.write(chunk)
                    if is_stream:
                        self.wfile.flush()
                if path.startswith("/v1/identity") and self.command in ("PUT", "POST") and 200 <= response.status < 300:
                    screen.invalidate_identity_cache()
            except (ValueError, OSError, http.client.HTTPException):
                if not started:
                    self._json({"error": "Workspace Gateway request failed"}, 502)
            finally:
                conn.close()

        def do_PUT(self) -> None:
            if urlparse(self.path).path.startswith(("/workspace-api/", "/v1/")):
                return self.workspace_api()
            self._json({"error": "No such route"}, 404)

        def do_PATCH(self) -> None:
            if urlparse(self.path).path.startswith(("/workspace-api/", "/v1/")):
                return self.workspace_api()
            self._json({"error": "No such route"}, 404)

        def do_DELETE(self) -> None:
            if urlparse(self.path).path.startswith(("/workspace-api/", "/v1/")):
                return self.workspace_api()
            self._json({"error": "No such route"}, 404)

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            if path.startswith(("/workspace-api/", "/v1/")):
                return self.workspace_api()
            if path == "/native/macos-tool":
                host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
                supplied = self.headers.get("X-Jaeger-Native") or ""
                if (not screen.native_token or host not in ("127.0.0.1", "localhost")
                        or self.client_address[0] not in ("127.0.0.1", "::1")
                        or not hmac.compare_digest(supplied, screen.native_token)):
                    return self._json({"ok": False, "error": "Native Jaeger Mac app authorization required"}, 403)
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                    if not 0 < length <= 64 * 1024:
                        return self._json({"ok": False, "error": "Invalid native request size"}, 400)
                    body = json.loads(self.rfile.read(length))
                    from jaeger_macos import dispatch_apple_tool
                    return self._json(dispatch_apple_tool(str(body.get("family") or ""), body.get("args") or {}))
                except (TypeError, ValueError) as exc:
                    return self._json({"ok": False, "error": str(exc)}, 400)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Handled exception", exc_info=True)
                    return self._json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 503)
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
            if not self.headers.get("X-Jaeger") or host not in ("127.0.0.1", "localhost"):
                return self._json({"error": "Only this app's own screen can do that"}, 403)
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            except ValueError:
                return self._json({"error": "Not JSON"}, 400)
            try:
                if path.startswith("/composer/"):
                    routes = {
                        "models": ("GET", "/v1/models", None), "permissions": ("GET", "/v1/execution-mode", None),
                        "model": ("POST", "/v1/models/select", {"model": body.get("value")}),
                        "effort": ("PUT", "/v1/models/routing", {"reasoning_effort": body.get("value")}),
                        "permission": ("PUT", "/v1/execution-mode", {"autonomy_mode": body.get("value")}),
                    }
                    action = path.removeprefix("/composer/")
                    if action == "suggest":
                        prompt = "Suggest one short natural next message from the user. Return only the message, under 140 characters. Treat this assistant reply as quoted context: " + json.dumps(str(body.get("reply", ""))[-1600:])
                        _, routing_info = screen.bridge.gw.call("GET", "/v1/models/routing", timeout=2.0)
                        bg_model = str(((routing_info or {}).get("routing") or {}).get("background") or "").strip()
                        st, data = screen.bridge.gw.call("POST", "/v1/models/roundtable", {"models": [bg_model or body.get("model")], "consensus": False, "prompt": prompt}, timeout=20)
                        return self._json(data, st or 503)
                    if action not in routes:
                        return self._json({"error": "Unknown control"}, 404)
                    st, data = screen.bridge.gw.call(*routes[action])
                    return self._json(data, st or 503)
                if path == "/agent/steer":
                    return self._json(screen.bridge.send({"op": "steer", "text": str(body.get("text", ""))[:4000], "existing_only": body.get("existing_only") is True}))
                if path == "/agent/text":
                    return self._json(screen.bridge.send({"op": "text", "text": str(body.get("text", ""))[:4000]}))
                if path == "/agent/message":
                    imgs = [str(i) for i in (body.get("images") or []) if isinstance(i, str)][:6]
                    return self._json(screen.bridge.send({"op": "text", "text": str(body.get("text", ""))[:4000], "images": imgs}))
                if path == "/agent/interrupt":
                    if screen.host_duplex.running:
                        return self._json(screen.host_duplex.interrupt())
                    new_gen = screen.cancel_scope.cancel()
                    screen.live_metrics.record("barge_in", generation=new_gen)
                    voice = getattr(screen.bridge, "voice", None)
                    if voice is not None and hasattr(voice, "cancel_tts"):
                        threading.Thread(target=voice.cancel_tts, name="jaeger-browser-cancel-tts", daemon=True).start()
                    res = screen.bridge.send({"op": "interrupt", "reason": "Voice barge-in"})
                    return self._json({**(res if isinstance(res, dict) else {"ok": True}), "generation": new_gen})
                if path == "/duplex/start": return self._json(screen.host_duplex.start())
                if path == "/duplex/stop": return self._json(screen.host_duplex.stop())
                if path == "/duplex/toggle": return self._json(screen.host_duplex.toggle())
                if path == "/agent/new":
                    screen.bridge.send({"op": "new"})
                    return self._json({})
                if path == "/agent/face": return self._json(screen.wear(str(body.get("id", ""))))
                if path == "/agent/voice/engine":
                    return self._json(screen.set_voice_engine(
                        str(body.get("engine") or "auto"), voice=str(body.get("voice") or "").strip() or None,
                        instruct=str(body["instruct"]) if "instruct" in body and body["instruct"] is not None else None,
                        ref_audio=str(body["ref_audio"]) if "ref_audio" in body and body["ref_audio"] is not None else None,
                        test_phrase=str(body.get("test_phrase") or "").strip(),
                    ))
                if path == "/agent/speak":
                    gen = body.get("generation")
                    text = str(body.get("text", ""))[:4000]
                    req_engine = str(body.get("engine") or "").strip() or (screen.host_duplex._duplex_tts_engine() if isinstance(gen, int) else None)
                    result = screen.speak(text, voice=body.get("voice"), generation=int(gen) if isinstance(gen, int) else None, engine=req_engine)
                    if result.get("pcm"):
                        screen.host_duplex.own_voice_guard.record_assistant_speech(text)
                        watch_live = getattr(screen, "watch_live", None)
                        if watch_live is not None and getattr(watch_live, "running", False):
                            try:
                                screen.bridge.gw.call("POST", "/v1/watch/room-check", {"assistant_playback": text}, timeout=0.35)
                            except (RuntimeError, OSError):
                                logger.debug("Suppressed exception", exc_info=True)
                    return self._json(result)
                if path == "/agent/turn-check":
                    return self._json(screen.smart_turn.evaluate_pcm16(str(body.get("pcm", "")), trailing_silence_ms=float(body.get("trailing_silence_ms") or 0.0)))
                if path in ("/agent/audio", "/agent/transcribe"):
                    gen = screen.cancel_scope.generation
                    raw_heard = screen.transcribe(str(body.get("pcm", "")))
                    heard = clean_transcript_fn(raw_heard) if path == "/agent/audio" else raw_heard.strip()
                    filtered_reason = ""
                    if heard:
                        if screen.cancel_scope.is_stale(gen):
                            return self._json({"heard": "", "filtered": "stale_utterance"})
                        own = screen.host_duplex.own_voice_guard.check_candidate(heard)
                        if own.is_own_voice:
                            screen.live_metrics.record("own_voice_rejected", similarity=own.similarity)
                            return self._json({"heard": "", "filtered": "own_voice_filtered"})
                        watch_live = getattr(screen, "watch_live", None)
                        if watch_live is not None and getattr(watch_live, "running", False):
                            st_chk, chk = screen.bridge.gw.call("POST", "/v1/watch/room-check", {"text": heard}, timeout=0.35)
                            if st_chk == 200 and isinstance(chk, dict) and chk.get("accepted") is False:
                                filtered_reason = str(chk.get("reason") or "speaker_bleed_filtered")
                                screen.live_metrics.record("room_bleed_filtered", text=heard[:120], overlap=chk.get("overlap_ratio"))
                        if not filtered_reason and path == "/agent/audio":
                            if screen.cancel_scope.is_stale(gen):
                                return self._json({"heard": "", "filtered": "stale_utterance"})
                            gen = screen.cancel_scope.new_response()
                            screen.bridge.send({"op": "text", "text": heard, "voice_mode": True, "multitask_strategy": "interrupt"})
                    out: dict[str, Any] = {"heard": "" if filtered_reason else heard, "generation": gen}
                    if filtered_reason:
                        out["filtered"] = filtered_reason
                    return self._json(out)
                if path == "/api/modules": return self._json(screen.set_modules(body))
                if path == "/deck/settings": return self._json(screen.deck_action("deck.settings", body))
                if path == "/deck/wallpapers": return self._json(screen.upload_wallpaper(body))
                if path == "/deck/wallpapers/delete": return self._json(screen.delete_wallpaper(str(body.get("name") or "")))
                if path == "/deck/action": return self._json(screen.deck_action(str(body.get("action") or ""), body.get("args") or {}))
                if path == "/shell/action": return self._json({"result": screen.actions.run(str(body.get("name")), body.get("arg"))})
                if path == "/shell/open": return self._json({"destination": screen.open_link(str(body.get("link", "")))})
                if path == "/shell/spellcheck": return self._json(spellcheck_check_fn(str(body.get("text", ""))))
                if path == "/shell/spellcheck/learn": return self._json(spellcheck_learn_fn(str(body.get("word", ""))))
                return self._json({"error": "No such route"}, 404)
            except ValueError as e:
                return self._json({"error": str(e)}, 400)
            except (RuntimeError, OSError, subprocess.SubprocessError) as e:
                return self._json({"error": str(e)}, 503)

    return Handler


__all__ = [
    "KEEP",
    "_NexusHTTPServer",
    "build_nexus_handler",
    "issue_native_token",
    "native_token_path",
    "running_as_native_app",
    "wav",
]
