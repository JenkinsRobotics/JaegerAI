from unittest.mock import MagicMock

import pytest

from jaeger_gateway.contracts import ContractValidationError
from jaeger_gateway.phone_mutations import mutate


HOME = "home-1"


@pytest.fixture(autouse=True)
def _home(monkeypatch):
    monkeypatch.setattr(
        "jaeger_gateway.phone_mutations.home_id", lambda profile, store: HOME
    )


def _caller(*, scopes=("phone:specialist",), is_owner=True):
    caller = MagicMock()
    caller.scopes = set(scopes)
    caller.is_owner = is_owner
    return caller


def _directory(row=None, handle=None):
    directory = MagicMock()
    directory.require_session.return_value = row or {"title": "Hello"}
    directory.authority._session_handle.return_value = handle or {
        "execution_state": "idle",
        "revision": 3,
        "execution_generation": 7,
    }
    directory.authority.dispatch.return_value = {
        "execution_state": "idle",
        "revision": 4,
        "execution_generation": 7,
    }
    return directory


def _dispatch_payload(directory):
    args, kwargs = directory.authority.dispatch.call_args
    assert args[0] == "session.mutate"
    assert callable(args[2])
    assert kwargs.get("caller") is not None
    return args[1]


def test_title_read_does_not_write():
    directory = _directory(row={"title": "Inbox"})
    caller = _caller()
    out = mutate(
        directory, caller, "session.title", {"session_id": "s1"}, "p"
    )
    assert out == {"title": "Inbox", "session_key": "s1"}
    directory.authority.dispatch.assert_not_called()


def test_title_read_via_session_key_does_not_write():
    directory = _directory(row={"title": "Inbox"})
    out = mutate(
        directory, _caller(), "session.title", {"session_key": "s1"}, "p"
    )
    assert out == {"title": "Inbox", "session_key": "s1"}
    directory.authority.dispatch.assert_not_called()


def test_title_read_on_home_does_not_write():
    directory = _directory(row={"title": "Home"})
    out = mutate(
        directory, _caller(), "session.title", {"session_id": HOME}, "p"
    )
    assert out == {"title": "Home", "session_key": HOME}
    directory.authority.dispatch.assert_not_called()


def test_title_set_dispatches_and_returns_pending_false():
    directory = _directory()
    caller = _caller()
    out = mutate(
        directory,
        caller,
        "session.title",
        {"session_id": "s1", "title": "  New title  "},
        "p",
    )
    assert out == {"pending": False, "title": "New title"}
    payload = _dispatch_payload(directory)
    assert payload == {
        "session_id": "s1",
        "expected_revision": 3,
        "expected_generation": 7,
        "title": "New title",
    }
    directory.require_session.assert_called_once_with(caller, "s1", "p")
    directory.authority._session_handle.assert_called_once_with(
        directory.require_session.return_value, caller=caller
    )


def test_title_rejects_empty_and_too_long_without_write():
    directory = _directory()
    with pytest.raises(ContractValidationError):
        mutate(
            directory,
            _caller(),
            "session.title",
            {"session_id": "s1", "title": "   "},
            "p",
        )
    with pytest.raises(ContractValidationError):
        mutate(
            directory,
            _caller(),
            "session.title",
            {"session_id": "s1", "title": "x" * 201},
            "p",
        )
    directory.authority.dispatch.assert_not_called()


def test_title_accepts_bounds():
    directory = _directory()
    mutate(
        directory,
        _caller(),
        "session.title",
        {"session_id": "s1", "title": "x"},
        "p",
    )
    mutate(
        directory,
        _caller(),
        "session.title",
        {"session_id": "s1", "title": "y" * 200},
        "p",
    )
    assert directory.authority.dispatch.call_count == 2


def test_archive_defaults_true():
    directory = _directory()
    caller = _caller()
    out = mutate(
        directory, caller, "session.archive", {"session_key": "s1"}, "p"
    )
    assert out == {"archived": True, "session_key": "s1"}
    payload = _dispatch_payload(directory)
    assert payload["archived"] is True
    assert payload["session_id"] == "s1"
    assert "title" not in payload


def test_archive_false():
    directory = _directory()
    out = mutate(
        directory,
        _caller(),
        "session.archive",
        {"session_id": "s1", "archived": False},
        "p",
    )
    assert out == {"archived": False, "session_key": "s1"}
    assert _dispatch_payload(directory)["archived"] is False


def test_matching_session_id_and_key_ok():
    directory = _directory()
    mutate(
        directory,
        _caller(),
        "session.archive",
        {"session_id": "s1", "session_key": "s1"},
        "p",
    )
    assert _dispatch_payload(directory)["session_id"] == "s1"


def test_session_id_session_key_conflict_no_write():
    directory = _directory()
    with pytest.raises(ContractValidationError):
        mutate(
            directory,
            _caller(),
            "session.archive",
            {"session_id": "a", "session_key": "b"},
            "p",
        )
    directory.require_session.assert_not_called()
    directory.authority.dispatch.assert_not_called()


def test_missing_session_ref_no_write():
    directory = _directory()
    with pytest.raises(ContractValidationError):
        mutate(directory, _caller(), "session.archive", {}, "p")
    directory.authority.dispatch.assert_not_called()


def test_home_write_rejected_4003_no_write():
    directory = _directory()
    with pytest.raises(ContractValidationError) as raised:
        mutate(
            directory,
            _caller(),
            "session.archive",
            {"session_id": HOME},
            "p",
        )
    assert raised.value.code == 4003
    directory.authority.dispatch.assert_not_called()
    with pytest.raises(ContractValidationError) as raised:
        mutate(
            directory,
            _caller(),
            "session.title",
            {"session_id": HOME, "title": "Nope"},
            "p",
        )
    assert raised.value.code == 4003
    directory.authority.dispatch.assert_not_called()


def test_busy_write_rejected_4003_no_write():
    directory = _directory(
        handle={
            "execution_state": "busy",
            "revision": 1,
            "execution_generation": 1,
        }
    )
    with pytest.raises(ContractValidationError) as raised:
        mutate(
            directory,
            _caller(),
            "session.archive",
            {"session_id": "s1"},
            "p",
        )
    assert raised.value.code == 4003
    directory.authority.dispatch.assert_not_called()


def test_forbidden_caller_no_write():
    directory = _directory()
    with pytest.raises(ContractValidationError):
        mutate(
            directory,
            _caller(scopes=()),
            "session.archive",
            {"session_id": "s1"},
            "p",
        )
    with pytest.raises(ContractValidationError):
        mutate(
            directory,
            _caller(is_owner=False),
            "session.title",
            {"session_id": "s1", "title": "X"},
            "p",
        )
    directory.authority.dispatch.assert_not_called()


def test_unknown_and_delete_no_write():
    directory = _directory()
    with pytest.raises(ContractValidationError):
        mutate(directory, _caller(), "session.delete", {"session_id": "s1"}, "p")
    with pytest.raises(ContractValidationError):
        mutate(directory, _caller(), "session.purge", {"session_id": "s1"}, "p")
    directory.authority.dispatch.assert_not_called()
    directory.require_session.assert_not_called()
