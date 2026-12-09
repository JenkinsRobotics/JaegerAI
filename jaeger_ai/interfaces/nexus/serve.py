"""Thin Nexus compatibility facade delegating HTTP/Deck/Voice endpoints to Gateway compat modules."""
from __future__ import annotations

import os
import sys
import threading
from pathlib import Path


def _ensure_gateway_pkg() -> None:
    try:
        import jaeger_gateway  # noqa: F401
        import jaeger_tools  # noqa: F401
    except ModuleNotFoundError:
        pkg_root = Path(__file__).resolve().parents[3] / "packages"
        for src in sorted(pkg_root.glob("*/src")):
            if src.is_dir() and str(src) not in sys.path:
                sys.path.insert(0, str(src))


_ensure_gateway_pkg()

from jaeger_gateway.nexus_deck_actions import execute_deck_action  # noqa: E402
from jaeger_gateway.nexus_deck_service import (  # noqa: E402
    build_deck_state, delete_wallpaper, enrich_modules_snapshot, list_wallpapers,
    resolve_wallpaper_file, set_screen_modules, upload_wallpaper,
)
from jaeger_gateway.nexus_http_compat import (  # noqa: E402
    KEEP, _NexusHTTPServer, build_nexus_handler, issue_native_token as _issue_native_token, wav,
)
from jaeger_gateway.nexus_screen_helpers import (  # noqa: E402
    HeadlightsController, screen_active_voice_id, screen_health, screen_live_config,
    screen_set_voice_engine, screen_speak, screen_transcribe, screen_voice_engines, screen_wear,
)

from . import faces, host_duplex, live_turn, shell, spellcheck  # noqa: E402

SCREEN = Path(os.environ.get("JAEGER_NEXUS_SCREEN") or Path.home() / ".cache/jaeger/nexus-ui/dist")


class Screen:
    """Compatibility Nexus HTTP & Droid Bridge facade backed by Gateway `/v1/*` and compat handlers."""

    def __init__(self, bridge, actions: shell.Actions, config: dict, port: int = 0):
        self.bridge, self.actions, self.config = bridge, actions, config
        self._identity_name_cache: tuple[float, str] = (0.0, str(config.get("name") or "Jaeger"))
        self.native_token = _issue_native_token()
        self.cancel_scope = live_turn.CancelScope()
        self.smart_turn = live_turn.SmartTurnEndpointer()
        self.live_metrics = live_turn.LiveMultimodalMetrics()
        self._webui_enabled = True
        saved = shell.load()
        wm = str(saved.get("deck_wallpaper_mode") or "auto").strip().lower()
        self._deck_wallpaper_mode = wm if wm in ("auto", "on", "off") else "auto"
        self._screen_input_enabled = bool(saved.get("screen_input_enabled", False))
        self._quiet_start_override, self._quiet_end_override = saved.get("quiet_start_hour"), saved.get("quiet_end_hour")
        self._autonomy_cache: tuple[float, dict] = (0.0, {})
        self._audio_out_cache: tuple[float, dict] = (0.0, {})
        self.headlights = HeadlightsController()
        self.native_deck = None
        if sys.platform == "darwin" and not os.environ.get("JAEGER_DISABLE_NATIVE_DECK"):
            try:
                from jaeger_hardware import NativeStreamDeckController
                self.native_deck = NativeStreamDeckController(
                    state_provider=self.deck_state, action_handler=self.deck_action,
                    settings_path=shell.STATE / "streamdeck.json", default_wallpaper=shell.STATE / "deck-wallpaper.png",
                )
            except Exception:  # noqa: BLE001
                self.native_deck = None
        self.host_duplex = host_duplex.HostFullDuplexController(self)
        from .watch_live import LivePlaybackWatch
        self.watch_live = LivePlaybackWatch(self)
        self.pending: dict | None = None
        self.http = _NexusHTTPServer(("127.0.0.1", port), self._handler())

    @property
    def url(self): return f"http://127.0.0.1:{self.http.server_port}/"

    def start(self):
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        if self.native_deck is not None and not os.environ.get("PYTEST_CURRENT_TEST"):
            try: self.native_deck.start()
            except Exception: pass  # noqa: BLE001
        return self

    def stop(self):
        for fn in (lambda: self.native_deck and self.native_deck.stop(), self.watch_live.stop, self.host_duplex.stop):
            try: fn()
            except Exception: pass  # noqa: BLE001
        try:
            if self.headlights.lit: self.headlights.set_power(False, reason="app_quit")
        except Exception: pass  # noqa: BLE001
        self.http.shutdown(); self.http.server_close()

    def wear(self, face_id: str) -> dict: return screen_wear(self, face_id, shell)
    def live_config(self) -> dict: return screen_live_config(self)
    def invalidate_identity_cache(self) -> None: self._identity_name_cache = (0.0, self._identity_name_cache[1])
    def open_link(self, link: str) -> dict:
        dest = shell.deep_link(link)
        if dest is None: raise ValueError("not a Jaeger link")
        self.pending = dest; self.actions.run("window.show")
        return dest
    def health(self): return screen_health(self)
    def voice_engines(self) -> dict: return screen_voice_engines(self, shell)
    def set_voice_engine(self, engine: str, *, voice: str | None = None, instruct: str | None = None, ref_audio: str | None = None, test_phrase: str = "") -> dict:
        return screen_set_voice_engine(self, shell, engine, voice=voice, instruct=instruct, ref_audio=ref_audio, test_phrase=test_phrase)
    def active_voice_id(self) -> str: return screen_active_voice_id(self, shell)
    def speak(self, text: str, voice: str | None = None, generation: int | None = None, engine: str | None = None, instruct: str | None = None) -> dict:
        return screen_speak(self, text, voice=voice, generation=generation, engine=engine, instruct=instruct)
    def transcribe(self, pcm_b64: str) -> str: return screen_transcribe(self, pcm_b64, wav)
    def _enrich_modules_snapshot(self, raw): return enrich_modules_snapshot(self, raw)
    def get_modules(self) -> dict:
        code, data = self.bridge.gw.call("GET", "/v1/system/modules", timeout=2.0)
        return self._enrich_modules_snapshot(data) if (code == 200 and isinstance(data, dict)) else {"ok": False, "error": "Gateway modules unavailable", "preset": "assistant", "presets": [], "modules": {}}
    def _is_module_enabled(self, module_id: str, *, default: bool = True) -> bool:
        entry = (self.get_modules().get("modules") or {}).get(module_id) if self.get_modules().get("ok") else None
        return bool(entry["enabled"]) if isinstance(entry, dict) and "enabled" in entry else default
    def set_modules(self, payload: dict) -> dict: return set_screen_modules(self, payload)
    def deck_state(self) -> dict: return build_deck_state(self)
    def list_wallpapers(self) -> dict: return list_wallpapers(shell.STATE, self.native_deck)
    def upload_wallpaper(self, body: dict) -> dict: return upload_wallpaper(shell.STATE, body, self.native_deck)
    def delete_wallpaper(self, name: str) -> dict: return delete_wallpaper(shell.STATE, name, self.native_deck)
    def resolve_wallpaper_file(self, name: str) -> Path | None: return resolve_wallpaper_file(shell.STATE, name)
    def deck_action(self, action: str, args: dict | None = None) -> dict: return execute_deck_action(self, action, args, shell_save_fn=shell.save)
    def _handler(self):
        return build_nexus_handler(self, screen_dir_fn=lambda: SCREEN, faces_file_fn=faces.file, clean_transcript_fn=host_duplex._clean_transcript_for_chat, spellcheck_check_fn=spellcheck.check_text, spellcheck_learn_fn=spellcheck.learn_word)
