import asyncio
import json
from unittest.mock import Mock

from aiohttp.test_utils import make_mocked_request
from jaeger_gateway import GatewayAuthPolicy, GatewayStore, create_gateway_app


def gateway(path):
    app = create_gateway_app(store=GatewayStore(path), coordinator=Mock(), hub=Mock(),
                             auth=GatewayAuthPolicy(tokens={"fixture": "owner:test", "guest": "guest:test"}))
    app.freeze()

    def request(operation, tab, *, token="fixture", status=200, raw=None, **fields):
        async def run():
            req = make_mocked_request("POST", f"/v1/settings/{operation}", headers={
                "Content-Type": "application/json", "Authorization": f"Bearer {token}"}, app=app)
            req._read_bytes = raw if raw is not None else json.dumps(dict(tab=tab, **fields)).encode()
            return await app._handle(req)
        response = asyncio.run(run())
        assert response.status == status, response.text
        body = json.loads(response.text)
        assert body["ok"] == (status == 200)
        return body["result"] if status == 200 else body["error"]
    return request


def test_persistence(tmp_path):
    path = tmp_path / "gateway.db"
    call = gateway(path)
    assert call("read", "sessions") == {"archive_days": 3, "idle_hide_hours": 24, "start_view": "new"}
    call("save", "appearance", patch={"theme": "light"})
    saved = call("save", "appearance", patch={"font_size": 20, "reduced_motion": True})
    assert saved == {"theme": "light", "font_size": 20, "reduced_motion": True}
    assert gateway(path)("read", "appearance") == saved
    assert gateway(tmp_path / "other.db")("read", "appearance") != saved
    assert gateway(path)("read", "sessions")["archive_days"] == 3


def test_backup(tmp_path):
    call = gateway(tmp_path / "gateway.db")
    call("save", "notifications", patch={"sound": True, "desktop": False})
    call("save", "sessions", patch={"archive_days": 90, "start_view": "last"})
    snapshot = call("action", "backup", action="export", input={})
    prefs = snapshot["preferences"]
    assert set(prefs) == {"appearance", "notifications", "sessions"}
    assert prefs["notifications"] == {"sound": True, "desktop": False}
    assert prefs["sessions"] == {"archive_days": 90, "idle_hide_hours": 24, "start_view": "last"}
    call("save", "sessions", patch={"archive_days": 0})
    for invalid in ({}, {**prefs, "unknown": {}}, {**prefs, "sessions": {"archive_days": 30}},
                    {**prefs, "appearance": {**prefs["appearance"], "font_size": 21}}):
        call("action", "backup", action="import", input={"preferences": invalid}, status=400)
        assert call("read", "sessions")["archive_days"] == 0
    assert call("action", "backup", action="import", input=snapshot) == snapshot
    assert call("action", "backup", action="export", input={}) == snapshot


def test_rejections(tmp_path):
    call = gateway(tmp_path / "gateway.db")
    call("read", "appearance", token="invalid", status=401)
    call("read", "appearance", token="guest", status=403)
    assert "Unsupported" in call("read", "tools", status=400)
    assert "Unsupported" in call("action", "backup", action="delete", status=400)
    call("read", "appearance", raw=b'{"tab":"sessions","tab":"appearance"}', status=400)
    call("read", "appearance", raw=b' ' * 8193, status=413)
    for tab, patch in [("appearance", {"font_size": 12.0}), ("appearance", {"font_size": 11}),
                       ("appearance", {"theme": "blue"}), ("appearance", {"reduced_motion": 1}),
                       ("sessions", {"archive_days": False}), ("sessions", {"start_view": "other"}),
                       ("notifications", {"sound": "false"}), ("notifications", {}),
                       ("notifications", {"desktop": True, "extra": "not stored"})]:
        call("save", tab, patch=patch, status=400)
    assert call("read", "notifications")["desktop"] is False
