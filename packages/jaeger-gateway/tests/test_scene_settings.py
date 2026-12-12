"""Display settings are independent projections, never a new companion clock."""

from itertools import product
from uuid import uuid4

import pytest
from jaeger_gateway import GatewayStore
from jaeger_gateway.awake import AwakeConflict


def operation(action, revision, **settings):
    return {
        "operation_id": str(uuid4()),
        "action": action,
        "revision": revision,
        **({"settings": settings} if settings else {}),
    }


def test_default_custom_restore_reset_and_menu_conflict(tmp_path):
    path = tmp_path / "db"
    store = GatewayStore(path)
    repo = store.awake
    initial = repo.snapshot()
    assert initial["first_wake"] is None and initial["state"] == "asleep"
    assert initial["settings"]["menu"] and initial["settings"]["workspace"]
    assert (
        not initial["settings"]["desktop"] and not initial["settings"]["journal_work"]
    )
    assert initial["settings"] == initial["recommendation"]
    custom = repo.apply(operation("custom", 0))
    assert custom["custom"] and custom["first_wake"] is None
    configured = repo.apply(
        operation("configure", 1, journal_work=True, workspace_size=130)
    )
    assert configured["settings"]["journal_work"]
    repo.apply(operation("defaults", 2))
    repo.apply(operation("defaults", 3))
    repo = GatewayStore(path).awake
    saved = repo.snapshot()
    assert saved["settings"] == initial["settings"] and not saved["custom"]
    assert saved["saved_custom"] == configured["settings"]
    # Toggling a menu scene must not restore journal consent or erase the saved setup.
    current = repo.apply(operation("configure", 4, menu=False))
    assert not current["settings"]["journal_work"]
    assert not current["settings"]["menu"]
    assert current["saved_custom"] == configured["settings"]
    with pytest.raises(AwakeConflict):
        repo.apply(operation("custom", 4))
    restored = repo.apply(operation("custom", 5))
    assert restored["settings"] == configured["settings"]
    repo.apply(operation("wake", 6))
    birth = repo.snapshot()["first_wake"]
    repo.apply(operation("reset_custom", 7))
    reset = GatewayStore(path).awake.snapshot()
    assert reset["first_wake"] == birth and reset["state"] == "awake"
    assert reset["saved_custom"] is None and not reset["custom"]
    assert repo.apply(operation("custom", 8))["settings"] == initial["settings"]


def test_eight_visibility_combinations_and_independent_ranges_survive_restart(tmp_path):
    path = tmp_path / "db"
    store = GatewayStore(path)
    sid = store.create_session()["session_id"]
    repo = store.awake
    born = repo.apply(operation("wake", 0))["first_wake"]
    values = {
        "menu_size": 60,
        "menu_opacity": 100,
        "desktop_size": 140,
        "desktop_opacity": 70,
        "workspace_size": 90,
        "workspace_opacity": 10,
    }
    revision = 1
    for visibility in product((True, False), repeat=3):
        choices = dict(zip(("menu", "desktop", "workspace"), visibility, strict=True))
        repo.apply(operation("configure", revision, **values, **choices))
        restored = GatewayStore(path).awake.snapshot()
        assert restored["first_wake"] == born and restored["state"] == "awake"
        assert {**values, **choices}.items() <= restored["settings"].items()
        assert store.get_session(sid) and repo.journal() == []
        revision += 1
    with pytest.raises(AwakeConflict):
        repo.apply(operation("configure", 1, desktop=True))
    assert repo.snapshot()["revision"] == revision


@pytest.mark.parametrize(
    "setting,value",
    [
        ("menu_size", True),
        ("workspace_size", 0),
        ("desktop_size", 141),
        ("desktop_opacity", "50"),
        ("menu_opacity", -1),
        ("workspace_opacity", 101),
        ("menu_opacity", 50.0),
        ("motion", 1),
        ("desktop", "false"),
    ],
)
def test_scene_settings_reject_invalid_ranges_and_types_without_mutating_state(
    tmp_path, setting, value
):
    repo = GatewayStore(tmp_path / "db").awake
    with pytest.raises(ValueError):
        repo.apply(operation("configure", 0, **{setting: value}))
    assert repo.snapshot()["revision"] == 0 and repo.snapshot()["first_wake"] is None
