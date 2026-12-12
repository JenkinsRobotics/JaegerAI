"""Keep source notices with the portable backend even when the WebUI is absent."""

import runpy
import subprocess
from pathlib import Path
from zipfile import ZipFile

import pytest

ROOT = Path(__file__).resolve().parents[2]
NOTICES = {
    "LICENSE": "LICENSE",
    "THIRD_PARTY_NOTICES.md": "THIRD_PARTY_NOTICES.md",
    "frontend/web/LICENSE": "licenses/Hermes-Agent-MIT.txt",
    "frontend/web/apps/desktop/src/plugins/hermes-bots/LICENSE": "licenses/Hermes-Bots-MIT.txt",
}


@pytest.mark.parametrize("missing", [False, True])
def test_portable_bundle_includes_tracked_notices_without_the_workbench(tmp_path, monkeypatch, missing):
    build = runpy.run_path(str(ROOT / "scripts/build-core.py"))["build"]
    checkout = tmp_path / "source"
    monkeypatch.setitem(build.__globals__, "REPO", checkout)
    for path in (*NOTICES, "scripts/install-core.py", "frontend/web/app.js"):
        target = checkout / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"fixture for {path}", encoding="utf-8")

    def tracked(command, *, cwd):
        assert cwd == checkout.resolve()
        assert command[:4] == ["git", "ls-files", "-z", "--"]
        # Withhold one file from the index even though it exists in the checkout.
        files = [name for name in NOTICES if name in command and not (missing and name == "frontend/web/LICENSE")]
        return b"\0".join(name.encode() for name in files)

    def build_wheels(command, *, check):
        assert check and "wheel" in command
        directory = Path(command[command.index("--wheel-dir") + 1])
        directory.mkdir()
        with ZipFile(directory / "jaeger_ai-0.0.8-py3-none-any.whl", "w") as wheel:
            wheel.writestr("jaeger_ai/__init__.py", "")

    monkeypatch.setattr(subprocess, "check_output", tracked)
    monkeypatch.setattr(subprocess, "run", build_wheels)
    destination = tmp_path / "release"
    if missing:
        with pytest.raises(ValueError, match="frontend/web/LICENSE"):
            build(destination)
        assert not list(destination.glob("*.zip"))
        return

    with ZipFile(build(destination)) as archive:
        assert set(archive.namelist()) == {
            *NOTICES.values(), "install-core.py", "wheelhouse/jaeger_ai-0.0.8-py3-none-any.whl"
        }
        for source, notice in NOTICES.items():
            assert archive.read(notice) == (checkout / source).read_bytes()
