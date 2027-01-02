from __future__ import annotations

import json
import plistlib
from argparse import Namespace
from pathlib import Path

import pytest

from scripts import ios_device as device


def enrollment():
    return {
        "name": "Tablet",
        "device": "target",
        "installation": "original",
        "team": "test",
        "gateway": "https://example.org",
        "expires": {"app": 4102444800},
    }


def test_exact_selection_and_redacted_inventory():
    row = enrollment()
    assert device.resolve([row], "tablet") is row
    for rows, key in [([row], "Tab"), ([row, row], "Tablet"), ([], "Tablet")]:
        with pytest.raises(device.ios.SigningError):
            device.resolve(rows, key)
    assert set(device.summary(row)) == {"name", "expires_utc", "expired", "due"}


@pytest.mark.parametrize("locked,confirm", [(True, True), (False, False)])
def test_reject_before_launch(tmp_path, monkeypatch, locked, confirm):
    (tmp_path / "devices.json").write_text(json.dumps([enrollment()]))
    monkeypatch.setattr(device, "check_target", lambda row: not locked)
    monkeypatch.setattr(
        device, "launch", lambda *args: pytest.fail("unexpected launch")
    )
    with pytest.raises(device.ios.SigningError, match="Unlock|Confirm"):
        device.execute(
            Namespace(action="check", device="Tablet", confirm=confirm), tmp_path, {}
        )


@pytest.mark.parametrize(
    "host,deadline",
    [
        ("https://other.example", 4102444800),
        ("https://example.org", 4000000000),
        ("http://127.0.0.1", 4102444800),
    ],
)
def test_reject_changes_before_install(tmp_path, monkeypatch, host, deadline):
    (tmp_path / "Info.plist").write_bytes(plistlib.dumps({"JaegerGatewayURL": host}))
    monkeypatch.setattr(device.ios, "inspect_bundle", lambda *args: {"app": deadline})
    monkeypatch.setattr(
        device.renewal, "idle", lambda row: pytest.fail("unsafe update")
    )
    with pytest.raises(device.ios.SigningError):
        device.checked_install(enrollment(), tmp_path)


def test_update_records_verified_installation(tmp_path, monkeypatch):
    row = enrollment()
    (tmp_path / "Info.plist").write_bytes(
        plistlib.dumps({"JaegerGatewayURL": row["gateway"]})
    )
    monkeypatch.setattr(device.ios, "inspect_bundle", lambda *args: row["expires"])
    monkeypatch.setattr(device.renewal, "idle", lambda r: None)
    result = {
        "bundleIdentifier": device.ios.APP,
        "builtByDeveloper": True,
        "version": "2",
        "bundleVersion": "1",
        "url": "file:///tmp/sample.app",
    }
    monkeypatch.setattr(device.ios, "install", lambda *args: result)
    device.checked_install(row, tmp_path)
    assert row["installation"] == device.renewal.identity(result)


def test_runner_ownership_and_interruption(tmp_path, monkeypatch):
    states = iter([True, False, True, False])
    monkeypatch.setattr(device.ios, "installed", lambda *args: next(states))
    calls = []
    monkeypatch.setattr(device.ios, "device_command", lambda *args: calls.append(args))

    def run(name, *args, **kwargs):
        if name == "xcodebuild":
            raise device.ios.SigningError("interrupted")

    monkeypatch.setattr(device.ios, "run", run)
    with pytest.raises(device.ios.SigningError, match="already installed"):
        device.run_audit(enrollment(), "keyboard", tmp_path)
    assert not calls
    with pytest.raises(device.ios.SigningError, match="interrupted"):
        device.run_audit(enrollment(), "keyboard", tmp_path)
    assert calls == [("target", "uninstall", "app", device.RUNNER)]


def test_no_provisioning_or_hardcoded_team():
    project = (Path(device.ROOT) / "apps/ios/DeviceAudit/project.yml").read_text()
    assert device.RUNNER.removesuffix(".xctrunner") in project
    assert "DEVELOPMENT_TEAM" not in project
