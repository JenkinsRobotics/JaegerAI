"""Regressions for the two Hermes iPhone app bugs reported on 2026-12-21.

1. Chat turns on the local model failed with
   "TypeError: replace() should be called on dataclass instances".
2. Session/usage responses omitted "actual_cost_usd", which the iPhone app
   decodes as a required key.
"""
from __future__ import annotations

from dataclasses import dataclass

from jaeger_gateway.phone_protocol import active_sessions, phone_result
from jaeger_gateway.phone_session_usage import with_session_usage
from jaeger_gateway.runtime_modules.turn_runner import _guard_fallback_legs
from jaeger_models.preflight import PreflightGuardedModel


@dataclass
class _Leg:
    model_id: str


@dataclass
class _Sticky:
    primary: _Leg
    fallbacks: tuple = ()
    overflow_fallbacks: tuple = ()


class _Gate:
    pass


def _guard(leg):
    return _Leg("guarded:" + leg.model_id)


def test_fallback_guard_survives_preflight_wrapper():
    sticky = _Sticky(_Leg("omlx:gemma-4-e4b-it-4bit"), fallbacks=(_Leg("omlx:lfm"),),
                     overflow_fallbacks=(_Leg("omlx:overflow"),))
    wrapped = PreflightGuardedModel(sticky, gate=_Gate())
    assert wrapped.fallbacks  # the wrapper forwards fallbacks, which triggered the old replace()

    result = _guard_fallback_legs(wrapped, _guard)

    assert result is wrapped
    assert isinstance(wrapped._inner, _Sticky)
    assert [leg.model_id for leg in wrapped._inner.fallbacks] == ["guarded:omlx:lfm"]
    assert [leg.model_id for leg in wrapped._inner.overflow_fallbacks] == ["guarded:omlx:overflow"]
    assert wrapped._inner.primary is sticky.primary


def test_fallback_guard_still_replaces_plain_dataclass():
    sticky = _Sticky(_Leg("a"), fallbacks=(_Leg("b"),))
    result = _guard_fallback_legs(sticky, _guard)
    assert isinstance(result, _Sticky)
    assert [leg.model_id for leg in result.fallbacks] == ["guarded:b"]
    assert sticky.fallbacks[0].model_id == "b"


def test_fallback_guard_leaves_unknown_wrapper_alone():
    class Opaque:
        fallbacks = (_Leg("x"),)

    opaque = Opaque()
    assert _guard_fallback_legs(opaque, _guard) is opaque


def test_session_usage_defaults_are_numeric():
    row = with_session_usage({"id": "s1"})
    assert row["actual_cost_usd"] == 0.0 and isinstance(row["actual_cost_usd"], float)
    assert row["estimated_cost_usd"] == 0.0
    assert row["input_tokens"] == 0
    kept = with_session_usage({"actual_cost_usd": 1.25, "input_tokens": 7})
    assert kept["actual_cost_usd"] == 1.25 and kept["input_tokens"] == 7


def _row(sid="sess_1"):
    return {"session_id": sid, "title": "T", "created_at": 1.0, "updated_at": 2.0,
            "message_count": 3, "execution_state": "idle"}


def test_ws_session_list_rows_carry_actual_cost():
    for wire in (True, False):
        out = phone_result("session.list", {"sessions": [_row()], "next_offset": None}, hermes_wire=wire)
        assert out["sessions"], wire
        for row in out["sessions"]:
            assert row["actual_cost_usd"] == 0.0
            assert row["estimated_cost_usd"] == 0.0


def test_active_sessions_carry_actual_cost():
    out = active_sessions([_row()], "sess_1", {"sess_1"}, "omlx:gemma-4-e4b-it-4bit")
    assert out["sessions"][0]["actual_cost_usd"] == 0.0


def test_profile_session_rows_carry_actual_cost():
    from jaeger_gateway.phone_api_profiles_sessions import _format_session_row

    row = _format_session_row(_row())
    assert row["actual_cost_usd"] == 0.0 and row["estimated_cost_usd"] == 0.0


def test_missing_omlx_model_falls_back_to_served_model(monkeypatch):
    from jaeger_gateway.runtime_modules import turn_model_router as router

    monkeypatch.setattr(router, "_served_omlx_ids", lambda: ("omlx:Qwen3-4B-Instruct-2507-4bit",))
    assert router.resolve_served_omlx_model("omlx:gemma-4-e4b-it-4bit") == "omlx:Qwen3-4B-Instruct-2507-4bit"
    assert router.resolve_served_omlx_model("omlx:Qwen3-4B-Instruct-2507-4bit") == "omlx:Qwen3-4B-Instruct-2507-4bit"
    assert router.resolve_served_omlx_model("chatgpt:something") == "chatgpt:something"


def test_unreachable_omlx_keeps_requested_model(monkeypatch):
    from jaeger_gateway.runtime_modules import turn_model_router as router

    monkeypatch.setattr(router, "_served_omlx_ids", lambda: ())
    assert router.resolve_served_omlx_model("omlx:gemma-4-e4b-it-4bit") == "omlx:gemma-4-e4b-it-4bit"


def test_phone_bridge_wires_shared_ws_state_keys(tmp_path):
    from aiohttp import web
    from jaeger_gateway.phone_ws_rpc_dispatch import (
        PHONE_BRIDGE_STATE_KEY,
        PHONE_TOOLS_PROVIDER_KEY,
        PHONE_WORKSPACE_ROOT_KEY,
    )
    from jaeger_gateway.routes_hermes_iphone_bridge import register_hermes_iphone_bridge_routes

    tools_fn = lambda: {"tools": []}
    app = web.Application()
    register_hermes_iphone_bridge_routes(
        app,
        tool_workspace=tmp_path,
        tools_provider=tools_fn,
    )
    assert PHONE_BRIDGE_STATE_KEY in app
    assert app[PHONE_WORKSPACE_ROOT_KEY] == tmp_path
    assert app[PHONE_TOOLS_PROVIDER_KEY] is tools_fn


def test_phone_token_store_persists_hashed_across_restarts(tmp_path):
    import time
    from jaeger_gateway.phone_token_store import PhoneTokenStore

    store1 = PhoneTokenStore(tmp_path)
    store1["raw-access-token"] = {"user_id": "basic:owner", "expires_at": time.time() + 3600, "revision": (1, 2, 3)}
    store1["raw-refresh-token"] = {"user_id": "basic:owner", "expires_at": time.time() + 3600, "refresh_for": "raw-access-token", "revision": (1, 2, 3)}

    disk = (tmp_path / "phone_bridge_tokens.json").read_text(encoding="utf-8")
    assert "raw-access-token" not in disk
    assert "raw-refresh-token" not in disk

    store2 = PhoneTokenStore(tmp_path)
    assert store2["raw-access-token"]["revision"] == (1, 2, 3)
    assert "raw-refresh-token" in store2
    store2.revoke_pair("raw-access-token")
    assert "raw-access-token" not in store2
    assert "raw-refresh-token" not in store2
