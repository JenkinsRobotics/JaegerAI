#!/usr/bin/env python3
"""Zero-dependency Elgato Stream Deck CLI helper for JaegerAI quick physical controls.

Works cleanly alongside the running Elgato Stream Deck.app (no USB HID conflict!).
Bind any button on your 5x3 Stream Deck or 8x4 MCP Deck to "System -> Open" or shell script:

  python3 -B tools/stream-deck/jaeger_deck.py voice.interrupt
  python3 -B tools/stream-deck/jaeger_deck.py droid.look_now
  python3 -B tools/stream-deck/jaeger_deck.py droid.camera_toggle
  python3 -B tools/stream-deck/jaeger_deck.py droid.track_toggle
  python3 -B tools/stream-deck/jaeger_deck.py droid.center
  python3 -B tools/stream-deck/jaeger_deck.py droid.look_left
  python3 -B tools/stream-deck/jaeger_deck.py droid.look_right
  python3 -B tools/stream-deck/jaeger_deck.py watch.recap
  python3 -B tools/stream-deck/jaeger_deck.py estop.toggle
  python3 -B tools/stream-deck/jaeger_deck.py state

Defaults to isolated prototype (:8788) if reachable, else production Nexus (:8798).
Override with JAEGER_DECK_URL=http://127.0.0.1:8788 (or --url).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from urllib.error import URLError
from urllib.request import Request, urlopen


def _resolve_base_url(explicit: str | None = None) -> str:
    if explicit:
        return explicit.rstrip("/")
    env = os.environ.get("JAEGER_DECK_URL", "").strip()
    if env:
        return env.rstrip("/")
    for candidate in ("http://127.0.0.1:8799", "http://127.0.0.1:8788", "http://127.0.0.1:8798"):
        try:
            with urlopen(f"{candidate}/deck/state", timeout=0.6) as resp:  # noqa: S310 - loopback
                if resp.status == 200:
                    return candidate
        except (URLError, OSError):
            continue
    return "http://127.0.0.1:8799"


def trigger_deck(action: str, *, base_url: str, extra: dict | None = None) -> dict:
    if action == "state":
        with urlopen(f"{base_url}/deck/state", timeout=4.0) as resp:  # noqa: S310 - loopback
            return json.loads(resp.read() or b"{}")
    payload: dict = {"action": action}
    if extra:
        payload["args"] = extra
    req = Request(
        f"{base_url}/deck/action",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-Jaeger": "1"},
        method="POST",
    )
    with urlopen(req, timeout=10.0) as resp:  # noqa: S310 - loopback
        return json.loads(resp.read() or b"{}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="JaegerAI Elgato Stream Deck physical button controller")
    parser.add_argument(
        "action",
        choices=[
            "state",
            "mode.cycle",
            "preset.apply",
            "module.toggle",
            "deck.wallpaper",
            "droid.headlights_toggle",
            "droid.headlights_on",
            "droid.headlights_off",
            "droid.wake_ritual",
            "droid.sleep_mode",
            "duplex.toggle",
            "duplex.start",
            "duplex.stop",
            "voice.interrupt",
            "droid.look_now",
            "droid.snap_note",
            "droid.camera_toggle",
            "droid.camera_on",
            "droid.camera_off",
            "droid.track_toggle",
            "droid.center",
            "droid.look_left",
            "droid.look_right",
            "droid.look_around",
            "watch.toggle",
            "watch.start",
            "watch.stop",
            "watch.recap",
            "daily.brief",
            "chat.new_topic",
            "estop.toggle",
        ],
    )
    parser.add_argument("--url", default=None, help="Explicit Nexus loopback URL (default auto-detect :8788 then :8798)")
    parser.add_argument("--prompt", default=None, help="Optional custom prompt for droid.look_now or watch.recap")
    parser.add_argument("--pid", type=int, default=None, help="Explicit Mac audio playback PID for watch.start")
    parser.add_argument("--preset", default=None, help="Preset name for preset.apply (assistant|voice|droid|privacy)")
    parser.add_argument("--module", default=None, help="Module ID for module.toggle (e.g. voice_duplex, camera_gimbal, stream_deck)")
    parser.add_argument("--mode", default=None, help="Wallpaper mode for deck.wallpaper (auto|on|off)")
    args = parser.parse_args(argv)
    base = _resolve_base_url(args.url)
    extra: dict = {}
    if args.prompt:
        extra["prompt"] = args.prompt
    if args.pid:
        extra["pid"] = args.pid
    if args.preset:
        extra["preset"] = args.preset
    if args.module:
        extra["module"] = args.module
    if args.mode:
        extra["mode"] = args.mode
    res = trigger_deck(args.action, base_url=base, extra=extra)
    print(json.dumps({"url": base, **res}, indent=2))
    return 0 if res.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
