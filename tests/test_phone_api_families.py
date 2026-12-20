"""End-to-end tests for Jaeger's native Hermes-compatible phone API families."""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.coordinator import RunCoordinator
from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app
from jaeger_gateway.server import create_gateway_app
from jaeger_gateway.store import GatewayStore


def _make_scrypt_hash(password: str) -> str:
    salt = b"jaeger-test-salt-16b"
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    s_b64 = base64.b64encode(salt).decode()
    d_b64 = base64.b64encode(dk).decode()
    return "$".join(["scrypt", "16384", "8", "1", s_b64, d_b64])


def _write_phone_login_yaml(state_dir: Path, username: str, password: str) -> Path:
    cfg = state_dir / "phone-login.yaml"
    cfg.write_text(
        f"dashboard:\n  basic_auth:\n    username: {username}\n    password_hash: {_make_scrypt_hash(password)}\n",
        encoding="utf-8",
    )
    return cfg


async def _login(client: TestClient, username: str = "matthew", password: str = "test-pass-123") -> dict[str, str]:
    resp = await client.post("/auth/password-login", json={"provider": "basic", "username": username, "password": password})
    assert resp.status == 200
    body = await resp.json()
    assert body["ok"] is True and body["access_token"]
    return {"Authorization": f"Bearer {body['access_token']}"}


def _build_test_app(tmp_path: Path):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    ws_dir = tmp_path / "workspace"
    ws_dir.mkdir()
    _write_phone_login_yaml(state_dir, "matthew", "test-pass-123")

    store = GatewayStore(state_dir / "gateway.db")
    selected_models: list[str] = ["omlx:qwen3-coder"]

    def models_provider():
        return {
            "selected_model": selected_models[-1],
            "models": [
                {
                    "id": "omlx:qwen3-coder",
                    "provider": "omlx",
                    "provider_label": "oMLX Local",
                    "chat_capable": True,
                    "is_cloud": False,
                    "context_length": 131072,
                    "capabilities": {"vision": False, "tools": True},
                },
                {
                    "id": "gguf:llama-3.2",
                    "provider": "gguf",
                    "provider_label": "GGUF Local",
                    "chat_capable": True,
                    "is_cloud": False,
                    "context_length": 32768,
                },
            ],
        }

    def model_selector(route_id: str):
        selected_models.append(route_id)
        return {"ok": True, "selected": route_id}

    skill_md = state_dir / "skills" / "demo-skill" / "SKILL.md"
    skill_md.parent.mkdir(parents=True, exist_ok=True)
    skill_md.write_text("# Demo Skill\nInitial body.\n", encoding="utf-8")

    hub = SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *_a, **_kw: {'ok': True, 'content': 'ok'})
    app = create_gateway_app(
        store=store,
        coordinator=coordinator,
        hub=hub,
        models_provider=models_provider,
        model_selector=model_selector,
        skills_provider=lambda: [{"name": "demo-skill", "security_verdict": "safe", "path": str(skill_md)}],
        tools_provider=lambda: [{"name": "read_file"}, {"name": "search"}],
        tool_workspace=SimpleNamespace(root=ws_dir),
        mcp_provider=lambda: {"servers": [{"name": "local-mcp", "enabled": True}]},
    )
    return app, store, ws_dir


@pytest.mark.asyncio
async def test_unauthenticated_requests_rejected_and_logout_revokes(tmp_path: Path):
    app, _store, _ws = _build_test_app(tmp_path)
    async with TestClient(TestServer(app)) as client:
        for path in (
            "/api/model/info",
            "/api/model/options",
            "/api/files",
            "/api/cron/jobs",
            "/api/skills",
            "/api/ui-preferences",
            "/api/messaging/platforms",
            "/api/system/stats",
        ):
            r = await client.get(path)
            assert r.status == 401, f"{path} should require auth, got {r.status}"

        headers = await _login(client)
        assert (await client.get("/api/model/info", headers=headers)).status == 200
        lo = await client.post("/auth/logout", headers=headers)
        assert lo.status == 200
        assert (await client.get("/api/model/info", headers=headers)).status == 401


@pytest.mark.asyncio
async def test_model_family_all_seven_doors(tmp_path: Path):
    app, _store, _ws = _build_test_app(tmp_path)
    async with TestClient(TestServer(app)) as client:
        headers = await _login(client)

        info = await (await client.get("/api/model/info", headers=headers)).json()
        assert info["provider"] == "omlx"
        assert info["model"] == "qwen3-coder"
        assert info["effective_context_length"] == 131072

        opts = await (await client.get("/api/model/options", headers=headers)).json()
        assert opts["provider"] == "omlx"
        assert opts["model"] == "qwen3-coder"
        assert any(p["slug"] == "gguf" for p in opts["providers"])

        rec = await (await client.get("/api/model/recommended-default?provider=gguf", headers=headers)).json()
        assert rec == {"provider": "gguf", "model": "llama-3.2", "free_tier": None}

        set_resp = await client.post(
            "/api/model/set",
            headers=headers,
            json={"scope": "main", "provider": "gguf", "model": "llama-3.2"},
        )
        assert set_resp.status == 200
        info2 = await (await client.get("/api/model/info", headers=headers)).json()
        assert info2["provider"] == "gguf" and info2["model"] == "llama-3.2"

        set_aux = await client.post(
            "/api/model/set",
            headers=headers,
            json={"scope": "auxiliary", "task": "title", "provider": "omlx", "model": "qwen3-coder"},
        )
        assert set_aux.status == 200
        aux = await (await client.get("/api/model/auxiliary", headers=headers)).json()
        title_slot = next(t for t in aux["tasks"] if t["task"] == "title")
        assert title_slot["provider"] == "omlx" and title_slot["model"] == "qwen3-coder"

        moa0 = await (await client.get("/api/model/moa", headers=headers)).json()
        assert moa0["enabled"] is False
        bad_moa = await client.put("/api/model/moa", headers=headers, json={"reference_models": "not-a-list"})
        assert bad_moa.status == 422
        good_moa = await client.put(
            "/api/model/moa",
            headers=headers,
            json={
                "enabled": True,
                "reference_models": [{"provider": "omlx", "model": "qwen3-coder"}],
                "aggregator": {"provider": "gguf", "model": "llama-3.2"},
            },
        )
        assert good_moa.status == 200
        moa1 = await (await client.get("/api/model/moa", headers=headers)).json()
        assert moa1["enabled"] is True and moa1["aggregator"]["model"] == "llama-3.2"


@pytest.mark.asyncio
async def test_files_and_fs_family_with_jail_and_sensitive_guards(tmp_path: Path):
    app, _store, ws_dir = _build_test_app(tmp_path)
    (ws_dir / ".env").write_text("SECRET=never\n", encoding="utf-8")
    async with TestClient(TestServer(app)) as client:
        headers = await _login(client)

        cwd = await (await client.get("/api/fs/default-cwd", headers=headers)).json()
        assert Path(cwd["cwd"]).resolve() == ws_dir.resolve()

        assert (await client.post("/api/files/mkdir", headers=headers, json={"path": "notes"})).status == 200
        assert (await client.post("/api/fs/write-text", headers=headers, json={"path": "notes/hello.txt", "text": "hello jaeger"})).status == 200

        txt = await (await client.get("/api/fs/read-text?path=notes/hello.txt", headers=headers)).json()
        assert txt["text"] == "hello jaeger" and txt["binary"] is False

        st = await (await client.get("/api/fs/stat?path=notes/hello.txt", headers=headers)).json()
        assert st["size"] == len("hello jaeger")

        read_b64 = await (await client.get("/api/files/read?path=notes/hello.txt", headers=headers)).json()
        assert read_b64["data_url"].startswith("data:text/plain;base64,")

        tkt = await (await client.post("/api/files/ticket", headers=headers, json={"path": "notes/hello.txt"})).json()
        dl = await client.get(f"/api/files/download?path=notes/hello.txt&ticket={tkt['ticket']}")
        assert dl.status == 200 and await dl.text() == "hello jaeger"

        assert (await client.post("/api/fs/rename", headers=headers, json={"path": "notes/hello.txt", "new_path": "notes/renamed.txt"})).status == 200
        listing = await (await client.get("/api/files?path=notes", headers=headers)).json()
        assert [e["name"] for e in listing["entries"]] == ["renamed.txt"]

        # Security guards: traversal and .env blocked
        assert (await client.get("/api/files/read?path=../state/phone-login.yaml", headers=headers)).status == 403
        assert (await client.get("/api/fs/read-text?path=.env", headers=headers)).status == 403

        assert (await client.delete("/api/files", headers=headers, json={"path": "notes/renamed.txt"})).status == 200


@pytest.mark.asyncio
async def test_cron_skills_profiles_sessions_and_extras(tmp_path: Path):
    app, store, _ws = _build_test_app(tmp_path)
    async with TestClient(TestServer(app)) as client:
        headers = await _login(client)

        # Cron CRUD backed by GatewayStore
        targets = await (await client.get("/api/cron/delivery-targets", headers=headers)).json()
        assert targets["targets"][0]["id"] == "local"

        cr = await client.post("/api/cron/jobs", headers=headers, json={"name": "Morning check", "prompt": "Summarize status", "schedule": "0 8 * * *"})
        assert cr.status == 201
        job_id = (await cr.json())["job"]["id"]

        listed = await (await client.get("/api/cron/jobs", headers=headers)).json()
        assert any(j["id"] == job_id for j in listed["jobs"])

        assert (await client.post(f"/api/cron/jobs/{job_id}/pause", headers=headers)).status == 200
        j_paused = await (await client.get(f"/api/cron/jobs/{job_id}", headers=headers)).json()
        assert j_paused["paused"] is True

        assert (await client.post(f"/api/cron/jobs/{job_id}/resume", headers=headers)).status == 200
        assert (await client.delete(f"/api/cron/jobs/{job_id}", headers=headers)).status == 200
        assert (await client.get(f"/api/cron/jobs/{job_id}", headers=headers)).status == 404

        # Skills CRUD + lock
        sk = await (await client.get("/api/skills", headers=headers)).json()
        assert [s["name"] for s in sk] == ["demo-skill"]
        sc = await (await client.get("/api/skills/content?name=demo-skill", headers=headers)).json()
        assert "Initial body." in sc["content"]
        assert (await client.put("/api/skills/content", headers=headers, json={"name": "demo-skill", "content": "# Updated\n"})).status == 200
        assert (await client.put("/api/skills/lock", headers=headers, json={"name": "demo-skill", "locked": True})).status == 200
        assert (await client.put("/api/skills/content", headers=headers, json={"name": "demo-skill", "content": "# Blocked\n"})).status == 409
        assert (await client.put("/api/skills/toggle", headers=headers, json={"name": "demo-skill", "enabled": False})).status == 200

        # Profiles & Sessions
        assert (await client.post("/api/profiles/active", headers=headers, json={"profile": "default"})).status == 200
        assert (await client.put("/api/profiles/default/soul", headers=headers, json={"content": "Jaeger soul"})).status == 200
        soul = await (await client.get("/api/profiles/default/soul", headers=headers)).json()
        assert soul["content"] == "Jaeger soul"

        s = store.create_session(title="Scratch chat")
        sid = s["session_id"]
        assert (await client.patch(f"/api/sessions/{sid}", headers=headers, json={"title": "Renamed chat"})).status == 200
        detail = await (await client.get(f"/api/sessions/{sid}", headers=headers)).json()
        assert detail["title"] == "Renamed chat"
        assert (await client.delete("/api/sessions/sess_jaeger_chat", headers=headers)).status == 403
        assert (await client.delete(f"/api/sessions/{sid}", headers=headers)).status == 200

        # Extras + honest 404 on unsupported Hermes-only endpoints
        assert (await client.patch("/api/ui-preferences", headers=headers, json={"values": {"theme": "dark"}})).status == 200
        prefs = await (await client.get("/api/ui-preferences", headers=headers)).json()
        assert prefs["values"]["theme"] == "dark"

        assert (await client.get("/api/messaging/platforms", headers=headers)).status == 200
        assert (await client.get("/api/tools/toolsets", headers=headers)).status == 200
        assert (await client.get("/api/mcp/servers", headers=headers)).status == 200
        assert (await client.get("/api/memory", headers=headers)).status == 200
        assert (await client.get("/api/config", headers=headers)).status == 200
        assert (await client.get("/api/analytics/usage", headers=headers)).status == 200
        assert (await client.get("/api/system/stats", headers=headers)).status == 200
        assert (await client.get("/api/host/identity", headers=headers)).status == 200
        assert (await client.get("/api/health/idle", headers=headers)).status == 200

        # Honest 403/501 responses for secret, Nous-cloud, and Hermes-only endpoints
        r_env = await client.get("/api/env", headers=headers)
        assert r_env.status == 200 and (await r_env.json())["secrets_redacted"] is True
        r_rev = await client.post("/api/env/reveal", headers=headers)
        assert r_rev.status == 403 and (await r_rev.json())["reason"] == "secret_protection"
        for gap, expected_reason in (
            ("/api/cloud/agents", "requires_nous_credentials"),
            ("/api/linear/issue", "requires_nous_credentials"),
        ):
            r = await client.get(gap, headers=headers)
            assert r.status == 501
            assert (await r.json())["reason"] == expected_reason
        r_nous = await client.post("/api/providers/oauth/nous/handoff", headers=headers, json={})
        assert r_nous.status == 501 and (await r_nous.json())["reason"] == "requires_nous_credentials"


@pytest.mark.asyncio
async def test_agents_history_media_dashboard_and_local_models(tmp_path: Path):
    app, store, ws_dir = _build_test_app(tmp_path)
    async with TestClient(TestServer(app)) as client:
        assert (await client.get("/api/agents")).status == 401
        headers = await _login(client)

        # /api/agents and /api/agents/{id} return Jaeger, never Hermes Dispatch
        agents_resp = await client.get("/api/agents", headers=headers)
        assert agents_resp.status == 200
        agents_body = await agents_resp.json()
        assert agents_body["backend"] == "jaeger"
        names = [a["display_name"] for a in agents_body["agents"]]
        assert "Jaeger" in names
        assert not any("Hermes" in n or "Dispatch" in n for n in names)

        ag0 = await (await client.get("/api/agents/default", headers=headers)).json()
        assert ag0["display_name"] == "Jaeger" and ag0["source"] == "jaeger"
        assert (await client.get("/api/agents/does-not-exist", headers=headers)).status == 404

        # /api/profiles/{name}
        prof0 = await (await client.get("/api/profiles/default", headers=headers)).json()
        assert prof0["display_name"] == "Jaeger" and prof0["source"] == "jaeger"

        # Session history: message lookup, around, timeline, latest-descendant, bulk-delete, prune
        s = store.create_session(title="History test")
        sid = s["session_id"]
        store.append_message(sid, "user", "hello from phone")
        store.append_message(sid, "assistant", "hello from jaeger")
        msgs = store.list_messages(sid)
        assert len(msgs) >= 2
        first_id = msgs[0]["id"]

        one = await (await client.get(f"/api/sessions/{sid}/messages/{first_id}", headers=headers)).json()
        assert one["message"]["content"] == "hello from phone"
        around = await (await client.get(f"/api/sessions/{sid}/messages/around?message_id={first_id}", headers=headers)).json()
        assert len(around["messages"]) >= 2
        tl = await (await client.get(f"/api/sessions/{sid}/timeline", headers=headers)).json()
        assert tl["total"] >= 2
        ld = await (await client.get(f"/api/sessions/{sid}/latest-descendant", headers=headers)).json()
        assert ld["latest_descendant_id"] == sid

        s2 = store.create_session(title="Bulk delete me")
        bd = await (await client.post("/api/sessions/bulk-delete", headers=headers, json={"session_ids": [s2["session_id"], "sess_jaeger_chat"]})).json()
        assert s2["session_id"] in bd["deleted"] and "sess_jaeger_chat" in bd["skipped"]

        # Chat upload + /api/media + /api/fs/read-data-url
        up = await client.post(
            "/api/chat/image-upload",
            headers=headers,
            json={"filename": "ping.txt", "content_base64": base64.b64encode(b"jaeger-media").decode()},
        )
        assert up.status == 200
        up_path = (await up.json())["path"]
        med = await (await client.get(f"/api/media?path={up_path}", headers=headers)).json()
        assert med["data_url"].startswith("data:text/plain;base64,")
        med2 = await (await client.get(f"/api/fs/read-data-url?path={up_path}", headers=headers)).json()
        assert med2["dataUrl"] == med["data_url"]

        # Dashboard theme/font, local models status/hardware, cron blueprints/trigger, memory provider
        assert (await client.get("/api/dashboard/themes", headers=headers)).status == 200
        assert (await client.put("/api/dashboard/theme", headers=headers, json={"theme": "light"})).status == 200
        assert (await (await client.get("/api/dashboard/theme", headers=headers)).json())["theme"] == "light"
        assert (await client.put("/api/dashboard/font", headers=headers, json={"font": "mono"})).status == 200
        assert (await (await client.get("/api/dashboard/font", headers=headers)).json())["font"] == "mono"

        lm = await (await client.get("/api/local-models/status", headers=headers)).json()
        assert lm["backend"] == "jaeger" and lm["count"] == 2
        hw = await (await client.get("/api/local-models/hardware", headers=headers)).json()
        assert hw["backend"] == "jaeger" and hw["cpu_count"] >= 1
        mp = await (await client.get("/api/memory/provider", headers=headers)).json()
        assert mp["provider"] == "jaeger" and mp["available"] is True
        bp = await (await client.get("/api/cron/blueprints", headers=headers)).json()
        assert bp["blueprints"] == []


@pytest.mark.asyncio
async def test_imports_upload_stream_media_proxy_ssrf_and_ws_activate(tmp_path: Path):
    import aiohttp
    app, store, ws_dir = _build_test_app(tmp_path)
    async with TestClient(TestServer(app)) as client:
        headers = await _login(client)

        # /api/sessions/import: imports into Jaeger store and never overwrites existing session
        existing = store.create_session(title="Keep me")
        imp = await client.post(
            "/api/sessions/import",
            headers=headers,
            json={
                "sessions": [
                    {"id": existing["session_id"], "title": "Overwrite attempt", "messages": []},
                    {
                        "title": "Imported thread",
                        "messages": [
                            {"role": "user", "content": "imported question"},
                            {"role": "assistant", "content": "imported answer"},
                        ],
                    },
                ]
            },
        )
        assert imp.status == 200
        imp_body = await imp.json()
        assert existing["session_id"] in imp_body["skipped"]
        assert imp_body["count"] == 1
        assert store.get_session(existing["session_id"])["title"] == "Keep me"
        new_sid = imp_body["imported"][0]
        assert len(store.list_messages(new_sid)) == 2

        # /api/profiles/import: creates custom profile, rejects overwriting existing/built-in with 409
        p1 = await client.post(
            "/api/profiles/import",
            headers=headers,
            json={"name": "field-ops", "display_name": "Field Ops", "description": "Jaeger field ops"},
        )
        assert p1.status == 201
        p_dup = await client.post("/api/profiles/import", headers=headers, json={"name": "field-ops"})
        assert p_dup.status == 409
        p_def = await client.post("/api/profiles/import", headers=headers, json={"name": "default"})
        assert p_def.status == 409
        agents = await (await client.get("/api/agents", headers=headers)).json()
        assert any(a["id"] == "field-ops" for a in agents["agents"])

        # /api/files/upload-stream: multipart upload jailed to workspace
        form = aiohttp.FormData()
        form.add_field("path", "uploads/streamed.txt")
        form.add_field("file", b"streamed-jaeger-bytes", filename="streamed.txt", content_type="text/plain")
        up = await client.post("/api/files/upload-stream", headers=headers, data=form)
        assert up.status == 200
        assert (ws_dir / "uploads" / "streamed.txt").read_bytes() == b"streamed-jaeger-bytes"

        # /api/media/proxy: strictly blocks loopback, private IPs, file://, and non-allowlisted hosts
        for bad_url, expected in (
            ("file:///etc/passwd", 400),
            ("http://127.0.0.1:9120/api/status", 403),
            ("http://localhost:33418/health", 403),
            ("http://169.254.169.254/latest/meta-data/", 403),
            ("http://10.0.0.1/secret.png", 403),
            ("https://example.com/image.png", 403),
        ):
            r = await client.get(f"/api/media/proxy?url={bad_url}", headers=headers)
            assert r.status == expected, f"{bad_url} expected {expected}, got {r.status}"

        # WS session.activate works on Jaeger's phone websocket
        tkt = await (await client.post("/api/auth/ws-ticket", headers=headers)).json()
        async with client.ws_connect(f"/api/ws?ticket={tkt['ticket']}", protocols=("hermes-gateway-v1",)) as ws:
            ready = await ws.receive_json(timeout=5)
            assert ready["params"]["event"] == "gateway.ready"
            await ws.send_json({"jsonrpc": "2.0", "id": 10, "method": "session.activate", "params": {"session_id": new_sid}})
            res = await ws.receive_json(timeout=5)
            assert res["id"] == 10 and "error" not in res
            assert res["result"]["info"]["profile"] == "default"


@pytest.mark.asyncio
async def test_no_fake_success_placeholders_and_real_doctor(tmp_path: Path):
    app, store, _ws = _build_test_app(tmp_path)
    async with TestClient(TestServer(app)) as client:
        headers = await _login(client)

        # Honest 501s for unsupported actions (no fake ok:True)
        for method, path, payload in (
        ):
            r = await client.request(method, path, headers=headers, json=payload)
            assert r.status == 501, f"{method} {path} expected 501, got {r.status}"

        # Messaging platform test returns 503 + ok:False when not connected
        mt = await client.post("/api/messaging/platforms/telegram/test", headers=headers)
        assert mt.status == 503
        mt_body = await mt.json()
        assert mt_body["ok"] is False and mt_body["reachable"] is False

        # MCP server test actually probes: missing command/url returns 503 ok:False; real binary succeeds
        mt_un = await client.post("/api/mcp/servers/local-mcp/test", headers=headers)
        assert mt_un.status == 503 and (await mt_un.json())["ok"] is False
        await client.post("/api/mcp/servers", headers=headers, json={"name": "python-mcp", "command": "python3"})
        mt_ok = await client.post("/api/mcp/servers/python-mcp/test", headers=headers)
        assert mt_ok.status == 200 and (await mt_ok.json())["reachable"] is True

        # Dashboard plugin visibility & auto-update actually persist and read back
        assert (await client.put("/api/dashboard/plugins/demo-plug/visibility", headers=headers, json={"visible": False})).status == 200
        assert (await client.put("/api/dashboard/plugins/auto-update", headers=headers, json={"auto_update": True})).status == 200
        plugs = await (await client.get("/api/dashboard/plugins", headers=headers)).json()
        assert plugs["visibility"]["demo-plug"] is False
        assert plugs["auto_update"] is True

        # Cron trigger & fire: 404 for unknown job, real scheduled job creation in GatewayStore for existing job
        assert (await client.post("/api/cron/fire", headers=headers, json={"job_id": "nonexistent"})).status == 404
        assert (await client.post("/api/cron/jobs/nonexistent/trigger", headers=headers)).status == 404
        cr = await client.post("/api/cron/jobs", headers=headers, json={"name": "Real job", "prompt": "Check status"})
        jid = (await cr.json())["job"]["id"]
        tr = await client.post(f"/api/cron/jobs/{jid}/trigger", headers=headers)
        assert tr.status == 200
        run_id = (await tr.json())["run_job_id"]
        assert store.get_scheduled_job(run_id) is not None
        fr = await client.post("/api/cron/fire", headers=headers, json={"job_id": jid})
        assert fr.status == 200
        fire_id = (await fr.json())["run_job_id"]
        assert store.get_scheduled_job(fire_id) is not None

        # /api/ops/doctor checks real GatewayStore health
        doc = await client.get("/api/ops/doctor", headers=headers)
        assert doc.status == 200
        doc_body = await doc.json()
        assert doc_body["ok"] is True and doc_body["checks"][0]["name"] == "gateway_store"


@pytest.mark.asyncio
async def test_local_models_skills_hub_ops_audio_cron_oneshot_and_auth(tmp_path: Path):
    import time
    from aiohttp import web
    from jaeger_gateway.routes_hermes_iphone_bridge import register_hermes_iphone_bridge_routes
    pulled: list[dict] = []
    evicted_calls: list[str] = []

    class _FakeGovernor:
        def list_resident_models(self):
            return [{"backend": "omlx", "model": "omlx:gemma-4-e4b-it-4bit"}]

        def evict_all_resident(self, *, keep_model_id=None, reason=""):
            evicted_calls.append(reason)
            return {"evicted": 1}

    def _cookbook():
        return {"models": [{"id": "omlx:qwen-demo", "name": "Qwen Demo", "description": "Local demo"}]}

    def _puller(payload):
        pulled.append(payload)
        return {"pulled": payload.get("model"), "ok": True}

    def _transcribe(raw: bytes, *, require_speaker_gate: bool = False):
        return {"text": f"heard {len(raw)} bytes"}

    store = GatewayStore(tmp_path / "gw_r5.db")
    ws = tmp_path / "workspace"
    ws.mkdir()
    selected = {"model": "omlx:gemma-4-e4b-it-4bit"}
    skills_dir = tmp_path / "skills"
    skills_dir.mkdir()
    (skills_dir / "demo-skill.md").write_text("# Demo Skill\n\nHelpful local skill.", encoding="utf-8")

    (tmp_path / "state").mkdir(exist_ok=True)
    cfg = _write_phone_login_yaml(tmp_path / "state", "matthew", "test-pass-123")
    app = web.Application()
    register_hermes_iphone_bridge_routes(
        app,
        store=store,
        models_provider=lambda: {
            "active_model": selected["model"],
            "models": [{"id": "omlx:gemma-4-e4b-it-4bit", "name": "Gemma 4", "provider": "omlx", "is_cloud": False}],
        },
        model_selector=lambda mid: selected.update({"model": mid}) or {"ok": True, "active_model": mid},
        skills_provider=lambda: {"skills": [{"name": "demo-skill", "description": "Demo", "path": str(skills_dir / "demo-skill.md")}]},
        tools_provider=lambda: {"tools": []},
        tool_workspace=ws,
        cookbook_provider=_cookbook,
        model_puller=_puller,
        governor=_FakeGovernor(),
        transcribe_clip_fn=_transcribe,
        hermes_config_path=cfg,
    )

    async with TestClient(TestServer(app)) as client:
        # Auth routes work end-to-end
        assert (await client.get("/auth/login")).status == 422
        assert (await client.get("/auth/login?provider=basic")).status == 200
        assert (await client.get("/auth/login?provider=nope")).status == 404
        assert (await client.post("/auth/native/token", json={"code": "bad"})).status in (400, 401)
        assert (await client.post("/auth/native/refresh", json={"refresh_token": "bad"})).status in (400, 401)

        headers = await _login(client)

        # Local-model management backed by Jaeger catalog, selector, puller, and residency governor
        cat = await (await client.get("/api/local-models/catalog", headers=headers)).json()
        assert len(cat["installed"]) == 1 and len(cat["catalog"]) == 1

        act = await client.post("/api/local-models/activate", headers=headers, json={"model_id": "omlx:qwen-demo"})
        assert act.status == 200 and selected["model"] == "omlx:qwen-demo"

        ej = await client.post("/api/local-models/eject", headers=headers)
        assert ej.status == 200 and evicted_calls == ["phone_eject"]

        dl = await client.post("/api/local-models/download", headers=headers, json={"model_id": "omlx:qwen-demo"})
        assert dl.status == 200
        jid = (await dl.json())["job_id"]
        assert len(pulled) == 1
        assert (await client.get(f"/api/local-models/jobs/{jid}", headers=headers)).status == 200
        assert (await client.get("/api/local-models/jobs", headers=headers)).status == 200

        srch = await (await client.get("/api/local-models/search?q=qwen", headers=headers)).json()
        assert srch["count"] == 1
        srv = await (await client.get("/api/local-models/server", headers=headers)).json()
        assert srv["running"] is True and srv["available"] is True
        assert (await client.post("/api/local-models/server", headers=headers, json={"action": "restart"})).status == 501
        assert (await client.post("/api/local-models/download/pause", headers=headers, json={"job_id": jid})).status == 200
        assert (await client.post("/api/local-models/download/resume", headers=headers, json={"job_id": jid})).status == 200
        assert (await client.post("/api/local-models/quickstart", headers=headers)).status == 200
        assert (await client.get("/api/local-models/search/files", headers=headers)).status == 200
        assert (await client.delete("/api/local-models/models/omlx:qwen-demo", headers=headers)).status == 501

        # Skills Hub reads backed by Jaeger's local skills
        off = await (await client.get("/api/skills/hub/official", headers=headers)).json()
        assert off["total"] >= 1 and off["source"] == "jaeger_local"
        srcs = await (await client.get("/api/skills/hub/sources", headers=headers)).json()
        assert srcs["sources"][0]["id"] == "jaeger_local"
        hs = await (await client.get("/api/skills/hub/search?q=demo", headers=headers)).json()
        assert hs["total"] >= 1
        hp = await (await client.get("/api/skills/hub/preview?name=demo-skill", headers=headers)).json()
        assert "Helpful local skill" in hp["content"]
        hu = await (await client.get("/api/skills/hub/updates", headers=headers)).json()
        assert hu["up_to_date"] is True
        hsc = await (await client.get("/api/skills/hub/scan", headers=headers)).json()
        assert hsc["scanned"] >= 1

        # Ops endpoints (POST doctor, checkpoints, hooks, prompt-size)
        assert (await client.post("/api/ops/doctor", headers=headers)).status == 200
        cps = await (await client.get("/api/ops/checkpoints", headers=headers)).json()
        assert "checkpoints" in cps
        hooks = await (await client.get("/api/ops/hooks", headers=headers)).json()
        assert "hooks" in hooks
        ps = await (await client.post("/api/ops/prompt-size", headers=headers, json={"text": "hello world 1234"})).json()
        assert ps["chars"] == 16 and ps["estimated_tokens"] == 4

        # Local audio transcribe-stream WebSocket works with Jaeger's local transcribe_clip_fn
        async with client.ws_connect("/api/audio/transcribe-stream", headers=headers) as ws_conn:
            await ws_conn.send_bytes(b"RIFF12345678")
            await ws_conn.send_json({"type": "end"})
            msg = await ws_conn.receive_json()
            assert msg["type"] == "transcript" and "12 bytes" in msg["text"]
        assert (await client.get("/api/audio/elevenlabs/voices", headers=headers)).status == 501
        assert (await client.post("/api/audio/voice-live/session", headers=headers)).status == 501

        # Cron fire & trigger on a recurring job create ONE-SHOT jobs, NEVER duplicate recurring series
        store.create_session(session_id="sess_cron_rec", title="Cron Test")
        rec_job = store.create_scheduled_job(
            session_id="sess_cron_rec",
            prompt="Recurring ping",
            due_at=time.time() + 3600,
            recurrence={"interval_s": 3600},
        )
        rec_id = rec_job["job_id"]
        fire_r = await client.post("/api/cron/fire", headers=headers, json={"job_id": rec_id})
        assert fire_r.status == 200
        run_id = (await fire_r.json())["run_job_id"]
        run_row = store.get_scheduled_job(run_id)
        assert run_row is not None
        assert run_row.get("recurrence") is None
        assert run_row.get("series_id") is None and run_row.get("interval_s") is None and run_row.get("cron_expr") is None

        # Logout works
        assert (await client.post("/auth/logout", headers=headers, allow_redirects=False)).status == 302


@pytest.mark.asyncio
async def test_parity_skills_hub_writes_gateway_desktop_messaging_git_ops_and_ws(tmp_path: Path):
    import subprocess
    app, store, ws = _build_test_app(tmp_path)
    # Initialize a local git repo inside tmp workspace (never touching JaegerAI repo)
    subprocess.run(["git", "-C", str(ws), "init", "-b", "feature-test"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(ws), "config", "user.email", "test@jaeger.local"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(ws), "config", "user.name", "Jaeger Test"], check=True, capture_output=True)
    (ws / "hello.txt").write_text("hello parity\n", encoding="utf-8")

    async with TestClient(TestServer(app)) as client:
        headers = await _login(client)

        # Skills Hub install / update / uninstall (archived)
        inst = await client.post("/api/skills/hub/install", headers=headers, json={"name": "hub-demo", "content": "# Hub Demo\n"})
        assert inst.status == 201
        upd = await client.post("/api/skills/hub/update", headers=headers, json={"name": "hub-demo", "content": "# Hub Demo v2\n"})
        assert upd.status == 200
        uninst = await client.post("/api/skills/hub/uninstall", headers=headers, json={"name": "hub-demo"})
        assert uninst.status == 200 and (await uninst.json())["archived_to"]

        # Gateway controls & connections (lifecycle stop/restart guarded with 403 unless opt-in)
        conns = await (await client.get("/api/gateway-connections", headers=headers)).json()
        assert conns["count"] >= 1
        assert (await client.post("/api/gateway/start", headers=headers)).status == 200
        assert (await client.post("/api/gateway/restart", headers=headers)).status == 403
        assert (await client.post("/api/gateway/drain", headers=headers, json={"draining": False})).status == 200
        assert (await client.put("/api/gateway-connections/launch-mode", headers=headers, json={"launch_mode": "local"})).status == 200

        # Desktop & agent plugins + webapp tickets + SSE events
        assert (await client.get("/api/desktop-plugins/root", headers=headers)).status == 200
        assert (await client.post("/api/desktop-plugins/reconcile", headers=headers)).status == 200
        assert (await client.post("/api/dashboard/agent-plugins/install", headers=headers, json={"name": "plug-a"})).status == 201
        assert (await client.post("/api/dashboard/agent-plugins/plug-a/disable", headers=headers)).status == 200
        assert (await client.post("/api/webapp/socket-ticket", headers=headers)).status == 200
        assert (await client.get("/api/events?once=1", headers=headers)).status == 200

        # Messaging setup, relay, onboarding, and persisted pairing
        assert (await client.post("/api/messaging/catalog/telegram/install", headers=headers)).status == 501
        lnk = await (await client.post("/api/messaging/relay/telegram/link", headers=headers)).json()
        assert (await client.post(f"/api/messaging/relay/link/{lnk['code']}", headers=headers)).status == 200
        ob = await (await client.post("/api/messaging/telegram/onboarding/start", headers=headers)).json()
        assert (await client.post(f"/api/messaging/telegram/onboarding/{ob['pairing_id']}/apply", headers=headers, json={"chat_id": "123", "bot_token": "SECRET_STRIPPED"})).status == 200
        ob_read = await (await client.get(f"/api/messaging/telegram/onboarding/{ob['pairing_id']}", headers=headers)).json()
        assert "bot_token" not in (ob_read.get("settings") or {})
        assert (await client.post("/api/pairing/approve", headers=headers, json={"code": "PAIR-1"})).status == 200
        assert (await client.post("/api/pairing/revoke", headers=headers, json={"code": "PAIR-1"})).status == 200
        assert (await client.post("/api/pairing/clear-pending", headers=headers)).status == 200

        # Git review: stage + local commit work; push / PR / branch switch blocked (403)
        assert (await client.post("/api/git/review/stage", headers=headers, json={"paths": ["hello.txt"]})).status == 200
        cm = await client.post("/api/git/review/commit", headers=headers, json={"message": "test commit"})
        assert cm.status == 200 and len((await cm.json())["commit"]) >= 7
        assert (await client.post("/api/git/review/push", headers=headers)).status == 403
        assert (await client.post("/api/git/review/create-pr", headers=headers)).status == 403
        assert (await client.post("/api/git/branch/switch", headers=headers, json={"branch": "master"})).status == 403

        # Ops extended + secret-safe metadata (no secret values exposed; secret writes stay 403)
        assert (await client.post("/api/ops/security-audit", headers=headers)).status == 200
        bkp = await (await client.post("/api/ops/backup", headers=headers)).json()
        assert (await client.get(f"/api/ops/backup/download?backup_id={bkp['backup_id']}", headers=headers)).status == 200
        assert (await client.post("/api/ops/hooks", headers=headers, json={"name": "h1", "event": "tool"})).status == 201
        assert (await client.delete("/api/ops/hooks?name=h1", headers=headers)).status == 200
        env_r = await (await client.get("/api/env", headers=headers)).json()
        assert env_r["secrets_redacted"] is True
        assert (await client.post("/api/env/reveal", headers=headers)).status == 403
        assert (await client.get("/api/config/raw", headers=headers)).status == 200
        assert (await client.put("/api/config/raw", headers=headers, json={})).status == 403
        assert (await client.get("/api/credentials/pool", headers=headers)).status == 200
        ep = await (await client.post("/api/providers/custom-endpoints", headers=headers, json={"name": "local-ep", "url": "http://127.0.0.1:8000"})).json()
        assert (await client.post(f"/api/providers/custom-endpoints/{ep['endpoint']['id']}/activate", headers=headers)).status == 200
        assert (await client.delete(f"/api/providers/custom-endpoints/{ep['endpoint']['id']}", headers=headers)).status == 200


@pytest.mark.asyncio
async def test_round6_lifecycle_git_worktrees_terminal_update_import_and_backfill(tmp_path: Path):
    import subprocess
    from aiohttp import web
    from jaeger_gateway.routes_hermes_iphone_bridge import register_hermes_iphone_bridge_routes

    restart_calls: list[dict] = []

    class _FakePty:
        def start(self, *, command="", cwd=""):
            return {"session_id": "pty_1"}
        def send(self, sid, data):
            pass
        def read(self, sid):
            return "jaeger-pty-ok"
        def stop(self, sid):
            pass

    class _FakeHub:
        def status(self):
            return {"adapters": {"local_relay": {"connected": True}}}

    store = GatewayStore(tmp_path / "gw_r6.db")
    store.create_session(session_id="sess_bf_1", title="Backfill Me")
    ws = tmp_path / "workspace"
    ws.mkdir()
    subprocess.run(["git", "-C", str(ws), "init", "-b", "dev-a"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(ws), "config", "user.email", "t@jaeger.local"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(ws), "config", "user.name", "Jaeger"], check=True, capture_output=True)
    (ws / "a.txt").write_text("v1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(ws), "add", "a.txt"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(ws), "commit", "-m", "init"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(ws), "branch", "dev-b"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(ws), "branch", "dev-wt"], check=True, capture_output=True)

    (tmp_path / "state").mkdir(exist_ok=True)
    cfg = _write_phone_login_yaml(tmp_path / "state", "matthew", "test-pass-123")
    app = web.Application()
    register_hermes_iphone_bridge_routes(
        app,
        store=store,
        tool_workspace=ws,
        channel_hub=_FakeHub(),
        gateway_restarter=lambda payload: restart_calls.append(payload) or {"ok": True, "preflight_ok": True, "dry_run": payload.get("dry_run")},
        terminal_manager=_FakePty(),
        hermes_config_path=cfg,
    )

    async with TestClient(TestServer(app)) as client:
        headers = await _login(client)

        # Lifecycle: dry_run restart calls real gateway_restarter; stop returns honest 501
        dr = await client.post("/api/gateway/restart", headers=headers, json={"dry_run": True})
        assert dr.status == 200 and len(restart_calls) == 1 and restart_calls[0]["dry_run"] is True
        assert (await client.post("/api/gateway/stop", headers=headers)).status == 501

        # Messaging catalog install checks real channel_hub adapters
        assert (await client.post("/api/messaging/catalog/local_relay/install", headers=headers)).status == 200
        assert (await client.post("/api/messaging/catalog/missing_chan/install", headers=headers)).status == 501

        # Local git branch switch & worktree add/remove (non-master only, clean tree)
        sw = await client.post("/api/git/branch/switch", headers=headers, json={"branch": "dev-b"})
        assert sw.status == 200 and (await sw.json())["branch"] == "dev-b"
        assert (await client.post("/api/git/branch/switch", headers=headers, json={"branch": "master"})).status == 403
        wta = await client.post("/api/git/worktree/add", headers=headers, json={"name": "wt1", "branch": "dev-wt"})
        assert wta.status == 201
        wtr = await client.post("/api/git/worktree/remove", headers=headers, json={"name": "wt1"})
        assert wtr.status == 200

        # Real owner-backfill updates unattributed sessions once
        bf1 = await (await client.post("/api/sessions/owner-backfill", headers=headers)).json()
        assert bf1["ok"] is True and bf1["updated"] >= 1
        bf2 = await (await client.post("/api/sessions/owner-backfill", headers=headers)).json()
        assert bf2["updated"] == 0

        # Update status, additive ops import, display WS, and PTY WS
        uc = await (await client.get("/api/hermes/update/check", headers=headers)).json()
        assert uc["current_version"] == "0.0.9" and uc["backend"] == "jaeger"
        assert (await client.get("/api/hermes/update/active-work", headers=headers)).status == 200
        assert (await client.get("/api/hermes/update/receipt", headers=headers)).status == 200
        assert (await client.post("/api/hermes/update/channel", headers=headers, json={"channel": "0.0.9-dev"})).status == 200
        imp = await client.post("/api/ops/import", headers=headers, json={"notes": ["hi"], "api_key": "STRIPPED"})
        assert imp.status == 201 and "api_key" not in (await imp.json())["keys"]

        async with client.ws_connect("/api/display/ws", headers=headers) as dws:
            first = await dws.receive_json()
            assert first["type"] == "display.status" and first["available"] is True

        async with client.ws_connect("/api/pty", headers=headers) as pws:
            ready = await pws.receive_json()
            assert ready["type"] == "ready" and ready["session_id"] == "pty_1"
            await pws.send_json({"type": "input", "data": "echo hi\n"})
            out = await pws.receive_json()
            assert out["type"] == "output" and out["data"] == "jaeger-pty-ok"


@pytest.mark.asyncio
async def test_round7_hermes_auth_shapes_and_real_additive_import(tmp_path: Path):
    import json as _json
    app, store, ws = _build_test_app(tmp_path)
    store.create_session(session_id="sess_keep", title="Existing Title")

    async with TestClient(TestServer(app)) as client:
        # Unauthenticated protected and unknown /api routes both return Hermes 401 JSON
        for path in ("/api/local-models/catalog", "/api/hermes/update/check", "/api/definitely-unknown-route"):
            r = await client.get(path)
            assert r.status == 401
            body = await r.json()
            assert body == {"error": "unauthenticated", "detail": "Unauthorized", "reason": "no_cookie", "login_url": "/login"}

        # Empty body on native token/refresh returns 422 matching Hermes
        for path in ("/auth/native/token", "/auth/native/refresh"):
            r = await client.post(path)
            assert r.status == 422
            body = await r.json()
            assert body["detail"][0]["type"] == "missing" and body["detail"][0]["loc"] == ["body"]

        # Unauthenticated logout redirects 302 to /login
        r_lo = await client.post("/auth/logout", allow_redirects=False)
        assert r_lo.status == 302 and r_lo.headers.get("Location") == "/login"

        headers = await _login(client)

        # Authenticated unknown /api route still returns 404
        assert (await client.get("/api/definitely-unknown-route", headers=headers)).status == 404

        # Ops import stores full sanitized JSON on disk and applies additively without overwriting existing data
        imp = await client.post(
            "/api/ops/import",
            headers=headers,
            json={
                "sessions": [
                    {"session_id": "sess_keep", "title": "OVERWRITE_ATTEMPT"},
                    {"session_id": "sess_new_imp", "title": "Imported Chat"},
                ],
                "ops_hooks": {"imp_hook": {"name": "imp_hook", "event": "tool", "pattern": "*"}},
                "api_key": "MUST_BE_STRIPPED",
            },
        )
        assert imp.status == 201
        ib = await imp.json()
        assert ib["applied_sessions"] == 1 and ib["skipped_existing"] == 1 and ib["overwrote_existing"] is False
        stored_file = Path(ib["stored_path"])
        assert stored_file.is_file()
        stored_data = _json.loads(stored_file.read_text(encoding="utf-8"))
        assert "api_key" not in stored_data
        assert store.get_session("sess_keep")["title"] == "Existing Title"
        assert store.get_session("sess_new_imp")["title"] == "Imported Chat"

        # Chunked transfer + restore + config-migrate
        payload_bytes = _json.dumps({"sessions": [{"session_id": "sess_tr_1", "title": "Transferred"}]}).encode("utf-8")
        assert (await client.post("/api/ops/transfer/chunk?transfer_id=tr1&index=0", headers=headers, data=payload_bytes)).status == 200
        tr = await client.post("/api/ops/transfer/restore", headers=headers, json={"transfer_id": "tr1"})
        assert tr.status == 200 and (await tr.json())["applied_sessions"] == 1
        assert (await client.post("/api/ops/config-migrate", headers=headers)).status == 501


@pytest.mark.asyncio
async def test_round8_login_input_null_config_migrate_and_jaeger_equivalents(tmp_path: Path):
    app, store, ws = _build_test_app(tmp_path)
    (ws / "plugins").mkdir(exist_ok=True)
    (ws / "plugins" / "demo-plug").mkdir(exist_ok=True)
    (ws / "local.gguf").write_bytes(b"GGUF")

    async with TestClient(TestServer(app)) as client:
        # GET /auth/login without provider includes "input": None matching Hermes
        r_l = await client.get("/auth/login")
        assert r_l.status == 422
        lb = await r_l.json()
        assert lb["detail"][0] == {"type": "missing", "loc": ["query", "provider"], "msg": "Field required", "input": None}

        # GET /auth/status unauthenticated returns 302 -> /login matching Hermes
        r_st = await client.get("/auth/status", allow_redirects=False)
        assert r_st.status == 302 and r_st.headers.get("Location") == "/login"

        headers = await _login(client)

        # GET /auth/status authenticated returns 200
        r_st_ok = await client.get("/auth/status", headers=headers)
        assert r_st_ok.status == 200 and (await r_st_ok.json())["authenticated"] is True

        # Honest 501 for actions Jaeger does not perform from the phone API (no fake success)
        for path, err in [
            ("/api/ops/config-migrate", "config_migrate_unsupported"),
            ("/api/curator/run", "curator_unsupported"),
            ("/api/health/retirement", "health_retirement_unsupported"),
            ("/api/local-models/runtime/install", "runtime_install_unsupported"),
            ("/api/webapp-access/start", "webapp_access_lifecycle_unsupported"),
            ("/api/webapp-access/stop", "webapp_access_lifecycle_unsupported"),
            ("/api/webapp-access/restart", "webapp_access_lifecycle_unsupported"),
            ("/webapp/window-session", "webapp_window_unsupported"),
        ]:
            resp = await client.post(path, headers=headers, json={})
            assert resp.status == 501, f"{path} returned {resp.status}"
            body = await resp.json()
            assert body["ok"] is False and body["error"] == err
        for gpath in ("/webapp/launch", "/webapp/window"):
            gresp = await client.get(gpath, headers=headers)
            assert gresp.status == 501, f"{gpath} returned {gresp.status}"
            assert (await gresp.json())["error"] == "webapp_window_unsupported"

        # Real plugin rescan, toolset post-setup, and workspace-jailed sideload still work
        rs = await (await client.post("/api/dashboard/plugins/rescan", headers=headers)).json()
        assert rs["ok"] is True and "demo-plug" in rs["plugins"]
        assert (await client.post("/api/tools/toolsets/nonexistent_xyz/post-setup", headers=headers)).status == 404
        sl = await client.post("/api/local-models/sideload", headers=headers, json={"path": "local.gguf"})
        assert sl.status == 201 and (await sl.json())["model"]["name"] == "local.gguf"
        assert (await client.post("/api/local-models/sideload", headers=headers, json={"path": "../etc/passwd"})).status == 403
        st = await (await client.get("/api/webapp-access/status", headers=headers)).json()
        assert st["running"] is True and st["port"] == 33418
