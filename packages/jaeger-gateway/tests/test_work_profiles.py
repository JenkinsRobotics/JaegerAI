import pytest
from jaeger_cognition import BUILTIN_SPECIALIST_AGENTS

from jaeger_gateway.runtime_modules.assignment_specialists import (
    _builtin_specialist_bot,
)
from jaeger_gateway.work_profiles import profiles, resolve_profile


def test_optional_templates(tmp_path):
    assert len(profiles(tmp_path)["profiles"]) == 6
    assert not list(tmp_path.iterdir())
    for spec in BUILTIN_SPECIALIST_AGENTS:
        assert (
            spec.discipline.strip()
            in _builtin_specialist_bot(spec.agent_id).instructions
        )


def test_saved_method_is_separate_and_versioned(tmp_path):
    create = {"action": "create", "name": "Tutor", "instructions": "Ask first."}
    with pytest.raises(ValueError):
        profiles(tmp_path, {**create, "permissions": "admin"})
    key = profiles(tmp_path, create)["changed"]
    old = resolve_profile(tmp_path, key)
    edit = {
        "action": "edit",
        "id": key,
        "version": 1,
        "name": "Tutor",
        "instructions": "Use examples.",
    }
    profiles(tmp_path, edit)
    assert old["instructions"] == "Ask first."
    assert resolve_profile(tmp_path, key)["version"] == 2
    with pytest.raises(ValueError):
        profiles(tmp_path, edit)
    profiles(tmp_path, {"action": "delete", "id": key, "version": 2})
    with pytest.raises(ValueError):
        resolve_profile(tmp_path, key)
