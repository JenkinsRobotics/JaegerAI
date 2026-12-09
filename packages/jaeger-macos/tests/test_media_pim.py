"""Unit tests for native macOS Contacts, Photos, Music & Find My Shortcuts bridges."""

from __future__ import annotations

import jaeger_macos.media_pim as media_pim


def test_contacts_photos_music_and_find_my_shortcut_bridges(monkeypatch) -> None:
    calls: list[tuple[str, str]] = []

    def fake_as(script: str, *, target: str = "", timeout_seconds: float = 10.0):
        calls.append((target, script))
        if target == "contacts":
            return {"ok": True, "stdout": "Alex Rivera | alex@example.com | 555-0100\n"}
        if target == "photos" and "albums" in script:
            return {"ok": True, "stdout": "Favorites\nRobotics\n"}
        if target == "photos":
            return {"ok": True, "stdout": "IMG_1001.JPG | Monday, Dec 8, 2026\n"}
        if target == "music" and "player state" in script:
            return {"ok": True, "stdout": "playing|Midnight City|M83|Hurry Up"}
        if target == "music":
            return {"ok": True, "stdout": ""}
        return {"ok": False, "error": "unexpected"}

    monkeypatch.setattr(media_pim, "run_applescript", fake_as)
    monkeypatch.setattr(media_pim, "run_shortcut", lambda name, timeout_seconds=12.0: {"ok": True, "stdout": f"Home ({name})"})

    c = media_pim.search_contacts("Alex")
    assert c["ok"] is True and c["contacts"][0]["email"] == "alex@example.com"
    assert media_pim.search_contacts("")["ok"] is False

    alb = media_pim.list_photo_albums()
    assert alb["ok"] is True and alb["albums"] == ["Favorites", "Robotics"]

    rec = media_pim.recent_photos(limit=5)
    assert rec["ok"] is True and rec["items"][0]["filename"] == "IMG_1001.JPG"

    np = media_pim.music_now_playing()
    assert np["ok"] is True and np["state"] == "playing" and np["artist"] == "M83"

    assert media_pim.music_control("pause")["ok"] is True
    assert media_pim.music_control("invalid_op")["ok"] is False

    fm = media_pim.check_find_my_shortcut("Find My Location")
    assert fm["ok"] is True and "Home" in fm["output"]
