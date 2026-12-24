"""Priority 1 regression tests for Build-Provenance receipt generation, verification, and HTTP endpoint."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import GatewayAuthPolicy, GatewayStore, SessionEventHub, create_gateway_app
from jaeger_gateway.build_provenance import (
    collect_build_provenance,
    read_provenance_receipt,
    verify_provenance_receipt,
    write_provenance_receipt,
)


def _init_temp_git_repo(repo: Path) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-C", str(repo), "init", "-b", "0.0.9-dev"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@jaeger.local"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Jaeger Test"], check=True, capture_output=True)
    (repo / "frontend" / "nexus").mkdir(parents=True)
    (repo / "frontend" / "nexus" / "package-lock.json").write_text('{"name":"nexus"}\n', encoding="utf-8")
    (repo / "dev").mkdir(parents=True)
    (repo / "dev" / "requirements-verify.txt").write_text("pytest==8.0.0\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init baseline"], check=True, capture_output=True)
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()


def test_build_provenance_clean_dirty_and_artifact_mismatch(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    sha = _init_temp_git_repo(repo)

    web_cache = tmp_path / "web_cache"
    gen = "web-0123456789abcdef0123456789abcdef"
    dist = web_cache / gen / "dist"
    dist.mkdir(parents=True)
    (dist / "index.html").write_text("<html>v1</html>", encoding="utf-8")
    (web_cache / "current").write_text(gen + "\n", encoding="utf-8")

    mac_app = tmp_path / "JaegerAI.app"
    (mac_app / "Contents" / "MacOS").mkdir(parents=True)
    (mac_app / "Contents" / "MacOS" / "JaegerAI").write_bytes(b"mach-o-binary-v1")
    (mac_app / "Contents" / "Info.plist").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">'
        '<plist version="1.0"><dict>'
        '<key>CFBundleShortVersionString</key><string>0.0.9</string>'
        '<key>JaegerGatewayURL</key><string>http://127.0.0.1:33418</string>'
        '</dict></plist>',
        encoding="utf-8",
    )

    state = tmp_path / "state"
    receipt = collect_build_provenance(
        state_dir=state,
        repo_root=repo,
        webui_cache=web_cache,
        macos_app_path=mac_app,
        benchmark_revision=sha,
    )
    assert receipt["git_commit"] == sha
    assert len(receipt["git_commit"]) == 40
    assert receipt["working_tree_clean"] is True
    assert receipt["working_tree_diff_sha256"] is None
    assert receipt["frontend_artifact_id"] == gen
    assert receipt["frontend_index_sha256"]
    assert receipt["lockfile_sha256"]
    assert receipt["macos_app_version"] == "0.0.9"
    assert receipt["macos_app_sha256"]
    assert receipt["benchmark_revision"] == sha

    written = write_provenance_receipt(state, receipt)
    assert written.is_file()
    reloaded = read_provenance_receipt(state)
    assert reloaded == receipt

    ok_check = verify_provenance_receipt(
        reloaded,
        expected_commit=sha,
        require_clean=True,
        webui_cache=web_cache,
        macos_app_path=mac_app,
    )
    assert ok_check["ok"] is True and ok_check["mismatches"] == []

    # Mutating the installed WebUI index must be caught immediately by verification
    (dist / "index.html").write_text("<html>tampered</html>", encoding="utf-8")
    bad_web = verify_provenance_receipt(
        reloaded,
        expected_commit=sha,
        require_clean=True,
        webui_cache=web_cache,
        macos_app_path=mac_app,
    )
    assert bad_web["ok"] is False
    assert any("frontend_index_sha256" in m for m in bad_web["mismatches"])

    # Dirtying the working tree must set working_tree_clean=False and record diff hash
    (repo / "dev" / "requirements-verify.txt").write_text("pytest==8.1.0\n", encoding="utf-8")
    dirty_receipt = collect_build_provenance(
        state_dir=state,
        repo_root=repo,
        webui_cache=web_cache,
        macos_app_path=mac_app,
    )
    assert dirty_receipt["working_tree_clean"] is False
    assert dirty_receipt["working_tree_dirty_count"] == 1
    assert dirty_receipt["working_tree_diff_sha256"]
    bad_dirty = verify_provenance_receipt(dirty_receipt, expected_commit=sha, require_clean=True, webui_cache=web_cache, macos_app_path=mac_app)
    assert bad_dirty["ok"] is False


@pytest.mark.asyncio
async def test_system_provenance_endpoint_requires_owner_access(tmp_path: Path) -> None:
    auth = GatewayAuthPolicy(
        tokens={"owner-tok": "owner:local", "guest-tok": "guest:viewer"},
        allow_loopback_unauthenticated=False,
    )
    app = create_gateway_app(
        store=GatewayStore(tmp_path / "gateway.db"),
        coordinator=None,
        hub=SessionEventHub(),
        auth=auth,
    )
    async with TestClient(TestServer(app)) as client:
        assert (await client.get("/v1/system/provenance", headers={"Authorization": "Bearer guest-tok"})).status == 403
        r_ok = await client.get("/v1/system/provenance", headers={"Authorization": "Bearer owner-tok"})
        assert r_ok.status == 200
        assert r_ok.headers.get("Cache-Control") == "no-store"
        body = await r_ok.json()
        assert body["ok"] is True
        assert body["live_provenance"]["schema_version"] == "1.0"
        assert "gateway_build_id" in body["live_provenance"]
