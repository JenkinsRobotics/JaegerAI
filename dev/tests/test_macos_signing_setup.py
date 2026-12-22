"""Tests for scripts/setup-macos-signing.py."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import re
import sys
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "setup-macos-signing.py"
FP_A = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
FP_B = "BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB"
SAMPLE_OUTPUT = (
    f'  1) {FP_A} "Jaeger Local Code Signing"\n'
    f'  2) {FP_B} "Developer ID Application: Example (TEAMID)"\n'
    "     2 valid identities found\n"
)


def _load_module():
    spec = importlib.util.spec_from_file_location("setup_macos_signing", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def setup_mod(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("JAEGER_MACOS_SIGN_IDENTITY", raising=False)
    calls: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        calls.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout=SAMPLE_OUTPUT, stderr="")

    mod = _load_module()
    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    mod._test_calls = calls  # type: ignore[attr-defined]
    return mod


def test_default_shows_ad_hoc_and_identities(setup_mod, capsys: pytest.CaptureFixture[str]) -> None:
    assert setup_mod.main([]) == 0
    assert setup_mod._test_calls == [
        ["/usr/bin/security", "find-identity", "-v", "-p", "codesigning"]
    ]
    out = capsys.readouterr().out
    assert "ad hoc (default" in out
    assert FP_A in out
    assert FP_B in out


def test_use_valid_fingerprint_writes_atomic_config(setup_mod, tmp_path: Path) -> None:
    assert setup_mod.main(["--use", FP_A.lower()]) == 0
    cfg = tmp_path / ".config" / "jaeger" / "macos-sign-identity"
    raw = cfg.read_text(encoding="utf-8")
    assert re.fullmatch(r"[0-9a-fA-F]{40}", raw.strip())
    assert raw.strip() == FP_A
    assert [p.name for p in cfg.parent.iterdir()] == ["macos-sign-identity"]


@pytest.mark.parametrize("bad", ["Jaeger Local Code Signing", "AAAA", "G" * 40])
def test_use_rejects_non_40_hex_fingerprint(setup_mod, tmp_path: Path, bad: str) -> None:
    assert setup_mod.main(["--use", bad]) != 0
    assert not (tmp_path / ".config" / "jaeger" / "macos-sign-identity").exists()


def test_use_rejects_missing_identity_on_machine(setup_mod, tmp_path: Path) -> None:
    assert setup_mod.main(["--use", "C" * 40]) != 0
    assert not (tmp_path / ".config" / "jaeger" / "macos-sign-identity").exists()


def test_never_silently_overwrites_without_replace(setup_mod, tmp_path: Path) -> None:
    cfg = tmp_path / ".config" / "jaeger" / "macos-sign-identity"
    assert setup_mod.main(["--use", FP_A]) == 0

    assert setup_mod.main(["--use", FP_B]) != 0
    assert cfg.read_text(encoding="utf-8").strip() == FP_A

    assert setup_mod.main(["--ad-hoc"]) != 0
    assert cfg.read_text(encoding="utf-8").strip() == FP_A

    assert setup_mod.main(["--use", FP_B, "--replace"]) == 0
    assert cfg.read_text(encoding="utf-8").strip() == FP_B

    assert setup_mod.main(["--ad-hoc", "--replace"]) == 0
    assert not cfg.exists() and not cfg.is_symlink()


def test_use_same_fingerprint_is_idempotent(setup_mod, tmp_path: Path) -> None:
    cfg = tmp_path / ".config" / "jaeger" / "macos-sign-identity"
    assert setup_mod.main(["--use", FP_A]) == 0
    assert setup_mod.main(["--use", FP_A.lower()]) == 0
    assert cfg.read_text(encoding="utf-8").strip() == FP_A


def test_ad_hoc_when_unset_is_idempotent(setup_mod, tmp_path: Path) -> None:
    assert setup_mod.main(["--ad-hoc"]) == 0
    assert not (tmp_path / ".config" / "jaeger" / "macos-sign-identity").exists()


def test_symlink_config_requires_replace(setup_mod, tmp_path: Path) -> None:
    cfg = tmp_path / ".config" / "jaeger" / "macos-sign-identity"
    cfg.parent.mkdir(parents=True)
    target = tmp_path / "other"
    target.write_text(FP_B, encoding="utf-8")
    cfg.symlink_to(target)

    assert setup_mod.main(["--use", FP_A]) != 0
    assert cfg.is_symlink()

    assert setup_mod.main(["--use", FP_A, "--replace"]) == 0
    assert not cfg.is_symlink()
    assert cfg.read_text(encoding="utf-8").strip() == FP_A


def test_security_failure_returns_nonzero(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    mod = _load_module()
    monkeypatch.setattr(
        mod.subprocess,
        "run",
        lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="keychain error"),
    )
    assert mod.main([]) != 0
