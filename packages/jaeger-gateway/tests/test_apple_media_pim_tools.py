"""Tests for wired `jaeger-macos/media_pim.py` tools in `tools_apple_pim.py`."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from jaeger_gateway.tools import make_tool_registrar
from jaeger_gateway.tools import tools_apple_pim as apple_mod
from jaeger_tools import ToolRegistry


class _StubMediaPim:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple, dict]] = []

    def search_contacts(self, query: str, *, limit: int = 10) -> dict:
        self.calls.append(("search_contacts", (query,), {"limit": limit}))
        return {"ok": True, "count": 1, "contacts": [{"name": "Ada Lovelace", "email": "ada@example.test", "phone": "555-0100"}]}

    def list_photo_albums(self, *, limit: int = 25) -> dict:
        self.calls.append(("list_photo_albums", (), {"limit": limit}))
        return {"ok": True, "count": 2, "albums": ["Favorites", "Robotics"]}

    def recent_photos(self, *, limit: int = 10) -> dict:
        self.calls.append(("recent_photos", (), {"limit": limit}))
        return {"ok": True, "count": 1, "items": [{"filename": "IMG_001.HEIC", "date": "2026-05-10"}]}

    def music_now_playing(self) -> dict:
        self.calls.append(("music_now_playing", (), {}))
        return {"ok": True, "state": "playing", "track": "Time", "artist": "Hans Zimmer", "album": "Inception"}

    def music_control(self, action: str) -> dict:
        self.calls.append(("music_control", (action,), {}))
        return {"ok": True, "action": action}

    def check_find_my_shortcut(self, shortcut_name: str = "Find My Location") -> dict:
        self.calls.append(("check_find_my_shortcut", (shortcut_name,), {}))
        return {"ok": True, "shortcut": shortcut_name, "output": "Home Office"}


def _build_registry(workspace: Path, *, portable_core: bool = False) -> ToolRegistry:
    registry = ToolRegistry(workspace=workspace)
    runtime = SimpleNamespace(portable_core=portable_core, tools=registry)
    reg = make_tool_registrar(runtime, registry=registry)
    apple_mod.register_apple_pim_tools(runtime, reg)
    return registry


def test_apple_media_pim_tools_registered_and_dispatch_cleanly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stub = _StubMediaPim()
    monkeypatch.setattr(apple_mod.sys, "platform", "darwin")
    monkeypatch.setattr(apple_mod, "_load_media_pim", lambda: stub)

    registry = _build_registry(tmp_path, portable_core=False)
    names = {t["name"] for t in registry.list_tools(limit=sys.maxsize)}
    assert {"apple_contacts", "apple_photos", "apple_music", "apple_find_my"} <= names

    # Contacts
    c_res = registry.execute("apple_contacts", {"query": "Ada", "limit": 5})
    assert c_res.ok
    c_body = json.loads(c_res.output)
    assert c_body["ok"] is True and c_body["contacts"][0]["name"] == "Ada Lovelace"

    # Photos: albums + recent
    p_albums = json.loads(registry.execute("apple_photos", {"action": "list_albums", "limit": 10}).output)
    assert p_albums["ok"] is True and p_albums["albums"] == ["Favorites", "Robotics"]
    p_recent = json.loads(registry.execute("apple_photos", {"action": "recent", "limit": 3}).output)
    assert p_recent["ok"] is True and p_recent["items"][0]["filename"] == "IMG_001.HEIC"

    # Music: now_playing + transport control
    m_now = json.loads(registry.execute("apple_music", {"action": "now_playing"}).output)
    assert m_now["ok"] is True and m_now["track"] == "Time"
    m_pause = json.loads(registry.execute("apple_music", {"action": "pause"}).output)
    assert m_pause["ok"] is True and m_pause["action"] == "pause"

    # Find My Shortcut
    f_res = json.loads(registry.execute("apple_find_my", {"shortcut_name": "Locate Keys"}).output)
    assert f_res["ok"] is True and f_res["shortcut"] == "Locate Keys" and f_res["output"] == "Home Office"


def test_apple_media_pim_tools_fail_closed_when_non_darwin_or_missing_module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    registry = _build_registry(tmp_path, portable_core=False)

    monkeypatch.setattr(apple_mod.sys, "platform", "linux")
    for tool_name, args in (
        ("apple_contacts", {"query": "Ada"}),
        ("apple_photos", {"action": "recent"}),
        ("apple_music", {"action": "now_playing"}),
        ("apple_find_my", {}),
    ):
        body = json.loads(registry.execute(tool_name, args).output)
        assert body["ok"] is False and body["unavailable"] is True and body["error"] == "macos_required"

    monkeypatch.setattr(apple_mod.sys, "platform", "darwin")
    monkeypatch.setattr(apple_mod, "_load_media_pim", lambda: None)
    body = json.loads(registry.execute("apple_contacts", {"query": "Ada"}).output)
    assert body["ok"] is False and body["unavailable"] is True and body["error"] == "media_pim_unavailable"


def test_apple_media_pim_tools_skipped_in_portable_core(tmp_path: Path) -> None:
    registry = _build_registry(tmp_path, portable_core=True)
    names = {t["name"] for t in registry.list_tools(limit=sys.maxsize)}
    assert {"apple_contacts", "apple_photos", "apple_music", "apple_find_my"}.isdisjoint(names)
