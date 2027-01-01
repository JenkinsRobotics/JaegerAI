from datetime import UTC, datetime, timedelta
from pathlib import Path
from plistlib import loads

import pytest

from scripts import ios_signing as ios

NOW = datetime(2027, 1, 1, tzinfo=UTC)


def profiles():
    return {
        ios.APP + suffix: {
            "TeamIdentifier": ["TEAM"],
            "ProvisionedDevices": ["phone"],
            "Entitlements": {"application-identifier": "TEAM." + ios.APP + suffix},
            "ExpirationDate": (NOW + timedelta(days=days)).replace(tzinfo=None),
        }
        for suffix, days in [("", 7), (".widgets", 2), (".share", 1)]
    }


def test_staged_build_keeps_extension_ids_and_checkout(tmp_path):
    source = Path(__file__).resolve().parents[2]
    info = Path("Sources/JaegerIOSApp/Info.plist")
    orig = (source / "apps/ios" / info).read_bytes()
    project = ios.stage(source, tmp_path, "https://hub.example", ios.APP)
    assert (source / "apps/ios" / info).read_bytes() == orig
    assert loads((project / info).read_bytes())["JaegerGatewayURL"] == "https://hub.example"
    spec = (project / "project.yml").read_text()
    assert all(f"PRODUCT_BUNDLE_IDENTIFIER: {key}\n" in spec for key in profiles())
    assert not list(project.glob("*.xcodeproj"))
    assert list((project / "Tests/JaegerIOSShellCoreTests").glob("*.swift"))


def test_expiries_are_utc_and_distinct():
    expiry = ios.validate(profiles(), ios.APP, "TEAM", "phone", NOW)
    assert expiry[ios.APP] == (NOW + timedelta(days=7)).timestamp()
    assert min(expiry.values()) == (NOW + timedelta(days=1)).timestamp()


@pytest.mark.parametrize("field", ["TeamIdentifier", "ProvisionedDevices", "ExpirationDate", "Entitlements", "missing"])
def test_reject_partial_or_mismatched_signing(field):
    data = profiles()
    if field == "missing":
        del data[ios.APP]
    else:
        data[ios.APP + ".share"][field] = {
            "TeamIdentifier": ["OTHER"], "ProvisionedDevices": ["tablet"],
            "ExpirationDate": NOW, "Entitlements": data[ios.APP]["Entitlements"],
        }[field]
    with pytest.raises(ios.SigningError):
        ios.validate(data, ios.APP, "TEAM", "phone", NOW)


@pytest.mark.parametrize("url", [None, "", "http://127.0.0.1:8790/", "https://localhost/", "https://[::1]",
                                  "http://hub.example/", "https://someone@hub.example/"])
def test_device_build_rejects_simulator_or_unsafe_gateway(url):
    with pytest.raises(ios.SigningError):
        ios.device_gateway(url)


def test_shared_storage_partitions_and_signatures(tmp_path):
    project = ios.stage(Path(__file__).resolve().parents[2], tmp_path, "https://hub.example")
    for suffix, scopes in [("", ["share", "widgets"]), (".share", ["share"]), (".widgets", ["widgets"])]:
        name = ios.APP + suffix
        expected = ["TEAM." + name, *["TEAM." + ios.APP + ".bridge." + s for s in scopes]]
        path = project / "Sources" / ("Bridge" + suffix + ".entitlements")
        groups = loads(path.read_bytes())["keychain-access-groups"]
        expanded = [s.replace("$(AppIdentifierPrefix)", "TEAM.").replace("$(PRODUCT_BUNDLE_IDENTIFIER)", name)
                    for s in groups]
        assert expanded == expected
        ios.check_groups(expanded, name, "TEAM", ios.APP)
        for bad in [[], expected[:-1], expected + ["TEAM.other"], list(reversed(expected))]:
            with pytest.raises(ios.SigningError):
                ios.check_groups(bad, name, "TEAM", ios.APP)
