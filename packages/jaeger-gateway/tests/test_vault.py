"""Focused tests for G9 local credential vault and masked secret requests."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import ModularGatewayRuntime
from jaeger_gateway.routes_vault import VAULT_KEY
from jaeger_gateway.vault import (
    EncryptedFileSecretBackend,
    KeychainSecretBackend,
    MASKED_VALUE,
    MemorySecretBackend,
    VaultService,
)
from jaeger_models import ReplayModel


def test_encrypted_file_backend_roundtrip_and_no_plaintext_on_disk(tmp_path: Path) -> None:
    backend = EncryptedFileSecretBackend(tmp_path)
    secret_val = "sk-super-secret-value-991827"
    backend.set_secret("vlt_1", {"api_key": secret_val})

    key_mode = stat.S_IMODE(os.stat(tmp_path / "vault.key").st_mode)
    assert key_mode == 0o600
    raw_enc = (tmp_path / "vault.enc").read_bytes()
    assert secret_val.encode("utf-8") not in raw_enc

    loaded = backend.get_secret("vlt_1")
    assert loaded == {"api_key": secret_val}
    assert backend.delete_secret("vlt_1") is True
    assert backend.get_secret("vlt_1") is None
    assert backend.delete_secret("vlt_1") is False


def test_keychain_backend_uses_stdin_never_argv() -> None:
    calls: list[dict[str, Any]] = []
    stored: dict[tuple[str, str], str] = {}

    def fake_runner(argv: list[str], **kwargs: Any) -> SimpleNamespace:
        calls.append({"argv": list(argv), "input": kwargs.get("input")})
        if argv[:2] == ["/usr/bin/security", "-i"]:
            cmd = kwargs["input"]
            parts = cmd.strip().split()
            svc = parts[parts.index("-s") + 1].strip('"')
            acc = parts[parts.index("-a") + 1].strip('"')
            hex_val = parts[parts.index("-X") + 1].strip('"')
            stored[(svc, acc)] = hex_val
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if argv[:2] == ["/usr/bin/security", "find-generic-password"]:
            svc = argv[argv.index("-s") + 1]
            acc = argv[argv.index("-a") + 1]
            if (svc, acc) not in stored:
                return SimpleNamespace(returncode=44, stdout="", stderr="not found")
            return SimpleNamespace(returncode=0, stdout=stored[(svc, acc)] + "\n", stderr="")
        if argv[:2] == ["/usr/bin/security", "delete-generic-password"]:
            svc = argv[argv.index("-s") + 1]
            acc = argv[argv.index("-a") + 1]
            if (svc, acc) not in stored:
                return SimpleNamespace(returncode=44, stdout="", stderr="not found")
            del stored[(svc, acc)]
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        raise AssertionError(f"Unexpected argv: {argv}")

    backend = KeychainSecretBackend(runner=fake_runner)
    secret_val = "kc-secret-token-42"
    backend.set_secret("vlt_kc1", {"password": secret_val})

    assert all(secret_val not in " ".join(c["argv"]) for c in calls)
    assert backend.get_secret("vlt_kc1") == {"password": secret_val}
    assert backend.delete_secret("vlt_kc1") is True
    assert backend.get_secret("vlt_kc1") is None


def test_vault_service_entries_requests_and_internal_lookup(tmp_path: Path) -> None:
    svc = VaultService(tmp_path / "vault.db", backend=MemorySecretBackend())
    secret_pw = "UltraSecretPassword!789"
    entry = svc.create_entry(
        label="GitHub Bot Login",
        kind="login",
        site_domain="https://GitHub.com/login",
        username="matthew",
        secrets={"password": secret_pw, "totp_seed": "JBSWY3DPEHPK3PXP"},
        tags=["Dev", "GitHub"],
        notes="Primary dev account",
    )
    assert entry["site_domain"] == "github.com"
    assert entry["field_names"] == ["password", "totp_seed"]
    assert entry["masked_fields"] == {"password": MASKED_VALUE, "totp_seed": MASKED_VALUE}
    assert secret_pw not in json.dumps(entry)

    db_bytes = (tmp_path / "vault.db").read_bytes()
    assert secret_pw.encode("utf-8") not in db_bytes

    assert svc.resolve_secret_for_internal_use(entry["entry_id"], "password") == secret_pw
    reloaded = svc.get_entry(entry["entry_id"])
    assert reloaded is not None and reloaded["last_used_at"] is not None

    assert len(svc.list_entries(kind="login", site_domain="github.com", tag="dev", query="matthew")) == 1
    assert len(svc.list_entries(kind="api_key")) == 0

    req = svc.create_request(
        label="Stripe API Key",
        kind="api_key",
        site_domain="stripe.com",
        reason="Need API key for read-only billing report",
        fields=["api_key"],
    )
    assert req["status"] == "pending"
    fulfilled_req, created_entry = svc.fulfill_request(
        req["request_id"],
        secrets={"api_key": "rk_live_secret_value_12345"},
        tags=["billing"],
    )
    assert fulfilled_req["status"] == "fulfilled"
    assert fulfilled_req["entry_id"] == created_entry["entry_id"]
    assert "rk_live_secret_value_12345" not in json.dumps(fulfilled_req)
    assert "rk_live_secret_value_12345" not in json.dumps(created_entry)
    assert svc.resolve_secret_for_internal_use(created_entry["entry_id"], "api_key") == "rk_live_secret_value_12345"

    req2 = svc.create_request(label="Unknown Key", kind="token")
    denied = svc.deny_request(req2["request_id"], note="Not needed")
    assert denied is not None and denied["status"] == "denied"


@pytest.mark.asyncio
async def test_vault_http_routes_never_leak_secrets_and_emit_events(tmp_path: Path) -> None:
    runtime = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    runtime.model = ReplayModel([{"content": "ok"}], model_id="local/test")
    app = runtime.build_app(serve_ui=False)
    events: list[tuple[str, dict[str, Any]]] = []
    sub, _sub_id = runtime.global_bus.subscribe()

    async with TestClient(TestServer(app)) as client:
        assert VAULT_KEY in app
        secret_val = "ghp_never_ever_return_me_999"

        # Non-owner request is rejected with 403.
        import jaeger_gateway.routes_vault as rv_mod
        orig_owner_check = rv_mod.owner_local_only
        rv_mod.owner_local_only = lambda _req: False  # type: ignore[assignment]
        try:
            r_denied = await client.get("/v1/vault/entries")
            assert r_denied.status == 403
        finally:
            rv_mod.owner_local_only = orig_owner_check

        r_create = await client.post(
            "/v1/vault/entries",
            json={
                "label": "GitHub PAT",
                "kind": "token",
                "site_domain": "github.com",
                "secrets": {"token": secret_val},
                "tags": ["git"],
            },
        )
        assert r_create.status == 201
        raw_create = await r_create.text()
        assert secret_val not in raw_create
        eid = json.loads(raw_create)["entry"]["entry_id"]

        r_list = await client.get("/v1/vault/entries?kind=token&tag=git")
        assert r_list.status == 200
        raw_list = await r_list.text()
        assert secret_val not in raw_list
        assert json.loads(raw_list)["summary"]["total_entries"] == 1

        r_get = await client.get(f"/v1/vault/entries/{eid}")
        assert r_get.status == 200
        assert secret_val not in (await r_get.text())

        new_secret = "ghp_rotated_secret_value_888"
        r_patch = await client.patch(
            f"/v1/vault/entries/{eid}",
            json={"label": "GitHub PAT (Rotated)", "secrets": {"token": new_secret}},
        )
        assert r_patch.status == 200
        raw_patch = await r_patch.text()
        assert new_secret not in raw_patch
        assert secret_val not in raw_patch
        assert app[VAULT_KEY].resolve_secret_for_internal_use(eid, "token") == new_secret

        r_req = await client.post(
            "/v1/vault/requests",
            json={
                "label": "OpenRouter Token",
                "kind": "api_key",
                "site_domain": "openrouter.ai",
                "reason": "Needed for fallback routing",
                "fields": ["api_key"],
            },
        )
        assert r_req.status == 201
        rid = (await r_req.json())["request"]["request_id"]

        req_secret = "sk-or-v1-masked-fulfill-secret-777"
        r_fulfill = await client.post(
            f"/v1/vault/requests/{rid}/fulfill",
            json={"secrets": {"api_key": req_secret}},
        )
        assert r_fulfill.status == 200
        raw_fulfill = await r_fulfill.text()
        assert req_secret not in raw_fulfill
        assert json.loads(raw_fulfill)["request"]["status"] == "fulfilled"

        r_audit = await client.get("/v1/vault/audit?limit=20")
        assert r_audit.status == 200
        raw_audit = await r_audit.text()
        assert secret_val not in raw_audit
        assert new_secret not in raw_audit
        assert req_secret not in raw_audit
        assert len(json.loads(raw_audit)["events"]) >= 4

        r_del = await client.delete(f"/v1/vault/entries/{eid}")
        assert r_del.status == 200
        assert (await r_del.json())["deleted"] is True

        while not sub.empty():
            ev = sub.get_nowait()
            events.append((ev.get("type") or ev.get("event", ""), ev))
        event_names = [e[0] for e in events]
        assert "vault.entry.updated" in event_names
        assert "vault.request.created" in event_names
        assert "vault.request.fulfilled" in event_names
        serialized_events = json.dumps(events)
        assert secret_val not in serialized_events
        assert new_secret not in serialized_events
        assert req_secret not in serialized_events
