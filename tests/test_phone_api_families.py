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
        assert r_env.status == 403 and (await r_env.json())["reason"] == "secret_protection"
        for gap, expected_reason in (
            ("/api/hermes/update/check", "hermes_specific"),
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
            ("POST", "/api/sessions/owner-backfill", {}),
            ("POST", "/api/pairing/approve", {}),
            ("POST", "/api/pairing/clear-pending", {}),
            ("POST", "/api/pairing/revoke", {}),
            ("POST", "/api/tools/toolsets/jaeger/post-setup", {}),
            ("POST", "/api/curator/run", {}),
            ("POST", "/api/health/retirement", {}),
            ("POST", "/api/dashboard/plugins/rescan", {}),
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
