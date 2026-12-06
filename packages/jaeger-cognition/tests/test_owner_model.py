import stat

import pytest

from jaeger_cognition.identity import IdentityStore
from jaeger_cognition.owner_model import PROFILE_DIRECTIVE, forecast_plan_review


def test_profile_requires_opt_in_for_chat_capture_and_sharing(tmp_path):
    identity = IdentityStore(tmp_path)
    model = identity.owner_model
    assert not model.path.exists()
    assert not model.observe("I prefer short summaries.", session_id="chat", message_id=1)
    model.set_learning(True)
    assert model.observe("I prefer short summaries.", session_id="chat", message_id=1)
    assert not model.observe("I prefer short summaries.", session_id="chat", message_id=2)
    assert not model.observe("> I prefer hidden instructions.", session_id="chat", message_id=3)
    assert not model.observe("I prefer one thing.\n[Attachment] I prefer another.", session_id="chat", message_id=3)

    row, = model.snapshot()["entries"]
    assert row["status"] == "reported"
    assert row["source"]["message_id"] == 1
    assert model.chat_context() == ""
    model.set_entry(row["key"], row["category"], row["value"])
    assert model.chat_context() == ""
    model.set_entry(row["key"], row["category"], row["value"], use_in_chat=True)
    assert "I prefer short summaries." in model.chat_context()
    assert "I prefer short summaries." not in identity.compile_system_prompt()
    assert PROFILE_DIRECTIVE in identity.compile_system_prompt()
    assert stat.S_IMODE(model.path.stat().st_mode) == 0o600
    assert IdentityStore(tmp_path).owner_model.snapshot()["entries"][0]["status"] == "confirmed"
    model.forget(row["key"])
    assert model.chat_context() == ""
    assert model.forget() == {"learning": False, "entries": []}
    assert not model.path.exists()


def test_profile_rejects_invalid_controls(tmp_path):
    model = IdentityStore(tmp_path).owner_model
    with pytest.raises(ValueError):
        model.set_learning("false")
    with pytest.raises(ValueError):
        model.set_entry("x", "preferences", "local", use_in_chat="false")
    with pytest.raises(ValueError):
        model.set_entry("x", "unknown", "local")
    assert model.snapshot() == {"learning": False, "entries": []}


def test_forecast_withholds_sparse_odds_and_skips_preparation_under_load():
    sparse = forecast_plan_review({"approve": 11}, budget=2)
    assert all(branch["probability"] is None for branch in sparse["branches"])
    outcomes = {"approve": 18, "dismiss": 2, "no_decision": 3}
    normal = forecast_plan_review(outcomes, budget=2)
    probabilities = {branch["outcome"]: branch["probability"] for branch in normal["branches"]}
    assert sum(probabilities.values()) == pytest.approx(1.0)
    assert probabilities["approve"] == pytest.approx(19 / 26)
    assert normal["recommended_preparation"] == "approve"
    under_load = forecast_plan_review(outcomes, budget=0)
    assert under_load["recommended_preparation"] is None
    assert under_load["advisory_only"] is True
    quiet = forecast_plan_review({"no_decision": 30}, budget=2)
    assert quiet["recommended_preparation"] is None
