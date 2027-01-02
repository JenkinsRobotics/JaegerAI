import json
import os
import plistlib

import pytest

from scripts import ios_renewal as renew
from scripts import ios_signing as ios

NOW = 1800000000
DAY = 86400


def device():
    return {
        "name": "phone",
        "status": "Enrolled",
        "device": "private-id",
        "team": "private-team",
        "installation": "pinned",
        "expires": {
            ios.APP: NOW + DAY * 6,
            ios.APP + ".share": NOW + DAY // 2,
            ios.APP + ".widgets": NOW + DAY * 2,
        },
    }


def test_earliest_extension_drives_due_and_duplicate_build_is_rejected():
    row = device()
    assert renew.due(row, NOW)
    assert not renew.due(row, NOW - DAY)
    assert not renew.improved(row["expires"], row["expires"])
    better = dict(row["expires"])
    better[ios.APP + ".share"] += DAY
    assert renew.improved(row["expires"], better)
    better[ios.APP] -= 1
    assert not renew.improved(row["expires"], better)
    del better[ios.APP]
    assert not renew.improved(row["expires"], better)


def test_install_identity_detects_out_of_band_updates():
    row = {
        "bundleIdentifier": ios.APP,
        "version": "0.0.9",
        "bundleVersion": "1",
        "builtByDeveloper": True,
        "url": "file:///first/JaegerIOS.app",
    }
    assert renew.identity(row) != renew.identity(
        dict(row, url="file:///second/JaegerIOS.app")
    )
    for changed in [
        None,
        dict(row, builtByDeveloper=False),
        dict(row, bundleIdentifier="other"),
    ]:
        with pytest.raises(ios.SigningError):
            renew.identity(changed)


def test_private_receipts_public_report_and_launch_job(tmp_path):
    row = device()
    renew.save(tmp_path / "private.json", [row])
    assert json.loads((tmp_path / "private.json").read_text()) == [row]
    if os.name == "posix":
        assert (tmp_path / "private.json").stat().st_mode & 0o077 == 0
    text = renew.report([row], NOW)
    assert (
        "private" not in text
        and "phone" in text
        and "share" in text
        and "widgets" in text
    )
    job = plistlib.loads(renew.job(tmp_path))
    assert job["StartInterval"] == 21600 and "check" in job["ProgramArguments"]
    assert row["device"] not in str(job) and row["team"] not in str(job)
    assert "Registration" not in str(job)


def test_one_blocked_device_does_not_change_expiry_or_stop_another():
    a, b = device(), dict(device(), name="tablet")

    def attempt(row):
        if row["name"] == "phone":
            raise ios.SigningError("Device unavailable")
        return dict(
            row,
            installation="new",
            expires=dict.fromkeys(row["expires"], NOW + 7 * DAY),
        )

    events = []
    renew.check([a, b], NOW, attempt, lambda: events.append(True))
    assert a["expires"] == device()["expires"] and a["status"] == "Device unavailable"
    assert b["installation"] == "new" and b["status"] == "Renewed"
    assert len(events) == 2
    renew.check([a, b], NOW + 300, lambda _: pytest.fail("repeated"), lambda: None)


def test_no_renewal_for_missing_or_changed_installation(tmp_path):
    row = device()
    for value in [
        None,
        {
            "bundleIdentifier": ios.APP,
            "version": "1",
            "bundleVersion": "2",
            "builtByDeveloper": True,
            "url": "file:///changed/JaegerIOS.app",
        },
    ]:
        with pytest.raises(ios.SigningError):
            renew.confirm(row, value)


def test_install_requires_new_profile_and_rechecks_device(tmp_path, monkeypatch):
    row = device()
    row["installation"] = renew.identity(
        {
            "version": "1",
            "bundleVersion": "1",
            "url": "old",
            "builtByDeveloper": True,
            "bundleIdentifier": ios.APP,
        }
    )
    current = {
        "version": "1",
        "bundleVersion": "1",
        "url": "old",
        "builtByDeveloper": True,
        "bundleIdentifier": ios.APP,
    }
    monkeypatch.setattr(renew, "STATE", tmp_path)
    monkeypatch.setattr(ios, "installed", lambda device: current)
    monkeypatch.setattr(
        ios, "install", lambda *args: pytest.fail("should never reach install")
    )
    monkeypatch.setattr(ios, "device_command", lambda *args: {"runningProcesses": []})
    monkeypatch.setattr(ios, "build", lambda *args: (tmp_path, row["expires"]))
    with pytest.raises(ios.SigningError, match="not extended"):
        renew.renew(row)

    def changed(*args):
        current["url"] = "another"
        return tmp_path, dict.fromkeys(row["expires"], NOW + DAY * 7)

    monkeypatch.setattr(ios, "build", changed)
    with pytest.raises(ios.SigningError, match="changed"):
        renew.renew(row)


def test_renewal_never_stops_an_active_chat(monkeypatch):
    row = device()
    current = {
        "version": "1",
        "bundleVersion": "1",
        "url": "old",
        "builtByDeveloper": True,
        "bundleIdentifier": ios.APP,
    }
    row["installation"] = renew.identity(current)
    monkeypatch.setattr(ios, "installed", lambda device: current)
    monkeypatch.setattr(
        ios,
        "device_command",
        lambda *args: {
            "runningProcesses": [{"executable": "file:///JaegerIOS.app/JaegerIOS"}]
        },
    )
    with pytest.raises(ios.SigningError, match="running"):
        renew.renew(row)
