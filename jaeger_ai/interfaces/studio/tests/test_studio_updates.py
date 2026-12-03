"""Product update ownership must never fall through to the Agent dependency."""

from types import SimpleNamespace
import pytest
from jaeger_ai.interfaces.studio import updates
from jaeger_agent.updates import catalog


def test_ai_checks_its_own_stable_releases_and_running_version(tmp_path, monkeypatch):
    app = SimpleNamespace(root=tmp_path)
    looked = []
    monkeypatch.setattr(
        catalog,
        "latest",
        lambda product: (
            looked.append(product)
            or {"latest_release": "v1.0.7", "update_available": True}
        ),
    )
    result = updates.info(app, check=True)
    assert looked[0].repository == updates.REPOSITORY
    assert (
        result["product_name"] == "Jaeger AI"
        and result["version"] == updates.__version__
    )
    assert not result["can_install"] and result["foundation_version"]
    assert updates.answer(app, "GET", "/api/updates", {})[0] == 200


def test_forged_install_cannot_upgrade_the_pinned_agent(tmp_path):
    app = SimpleNamespace(root=tmp_path)
    with pytest.raises(ValueError):
        updates.answer(app, "POST", "/api/updates/install", {"tag": "v1.6.1"})
    assert not hasattr(app, "updates")


def test_discovery_opt_out_persists_for_ai(tmp_path):
    app = SimpleNamespace(root=tmp_path)
    _, found = updates.answer(
        app, "POST", "/api/updates/preferences", {"automatic": False}
    )
    assert not found["automatic"]
    assert not updates.info(SimpleNamespace(root=tmp_path))["automatic"]
