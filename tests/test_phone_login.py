from pathlib import Path
from types import SimpleNamespace

import pytest

from jaeger_gateway.phone_login import select_config

@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.delenv("JAEGER_PHONE_HERMES_CONFIG", raising=False)
    return tmp_path

def _store(root: Path):
    db = root / "server" / "store.db"
    db.parent.mkdir()
    return SimpleNamespace(db_path=db)

def test_explicit_wins(home, tmp_path, monkeypatch):
    explicit = tmp_path / "explicit.yaml"
    monkeypatch.setenv("JAEGER_PHONE_HERMES_CONFIG", str(tmp_path / "env.yaml"))
    store = _store(tmp_path)
    (store.db_path.parent / "phone-login.yaml").write_text("")
    (home / ".hermes").mkdir()
    (home / ".hermes" / "config.yaml").write_text("")
    assert select_config(store, explicit) == explicit

def test_env_when_no_explicit(home, tmp_path, monkeypatch):
    env_path = tmp_path / "from-env.yaml"
    monkeypatch.setenv("JAEGER_PHONE_HERMES_CONFIG", str(env_path))
    store = _store(tmp_path)
    (store.db_path.parent / "phone-login.yaml").write_text("")
    assert select_config(store, None) == env_path
    assert select_config(None, None) == env_path

def test_store_yaml_if_exists(home, tmp_path):
    store = _store(tmp_path)
    p = store.db_path.parent / "phone-login.yaml"
    p.write_text("")
    assert select_config(store, None) == p

def test_store_directory_fail_closed_no_fallback(home, tmp_path):
    store = _store(tmp_path)
    p = store.db_path.parent / "phone-login.yaml"
    p.mkdir()
    (home / ".hermes").mkdir()
    (home / ".hermes" / "config.yaml").write_text("")
    assert select_config(store, None) == p

def test_store_symlink_fail_closed_no_fallback(home, tmp_path):
    store = _store(tmp_path)
    target = tmp_path / "missing.yaml"
    p = store.db_path.parent / "phone-login.yaml"
    p.symlink_to(target)
    (home / ".hermes").mkdir()
    (home / ".hermes" / "config.yaml").write_text("")
    assert select_config(store, None) == p

def test_existing_install_preserves_legacy(home, tmp_path):
    store = _store(tmp_path)
    (home / ".hermes").mkdir()
    (home / ".hermes" / "config.yaml").write_text("")
    assert select_config(store, None) == home / ".hermes" / "config.yaml"

def test_legacy_hermes_only_without_store(home):
    p = home / ".hermes" / "config.yaml"
    p.parent.mkdir()
    p.write_text("")
    assert select_config(None, None) == p

def test_default_jaeger_without_store_or_legacy(home):
    assert select_config(None, None) == home / ".jaeger" / "phone-login.yaml"
