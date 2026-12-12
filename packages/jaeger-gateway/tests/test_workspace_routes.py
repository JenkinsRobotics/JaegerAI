"""Local workbench reads against a disposable Gateway, grants and real Git."""

from __future__ import annotations

import asyncio
import os
import subprocess
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway import (
    GatewayAuthPolicy,
    GatewayStore,
    RunCoordinator,
    SessionEventHub,
    create_gateway_app,
)
from jaeger_gateway.authorized_tasks import AuthorizedGrantStore
from jaeger_gateway.tool_workspace import ToolWorkspace

pytestmark = pytest.mark.asyncio
LOCAL = {"Sec-Fetch-Site": "same-origin"}


@asynccontextmanager
async def workspace(tmp_path, *, auth=None):
    project = tmp_path / "Café project"
    project.mkdir()
    grants = AuthorizedGrantStore(tmp_path / "grants")
    store, hub = GatewayStore(tmp_path / "state"), SessionEventHub()
    coordinator = RunCoordinator(
        store=store, hub=hub, executor=lambda *_: pytest.fail("unexpected run")
    )
    try:
        app = create_gateway_app(
            store=store,
            coordinator=coordinator,
            hub=hub,
            tool_workspace=ToolWorkspace(project),
            auth=auth,
            authorized_tasks=SimpleNamespace(grants=grants),
        )
        async with TestClient(TestServer(app)) as client:
            yield project, grants, client
    finally:
        coordinator.close()


async def read(client, route, path=None, *, status=200, **params):
    if path is not None:
        params["path"] = str(path)
    response = await client.get("/v1/workspace/" + route, params=params, headers=LOCAL)
    assert response.status == status, await response.text()
    assert response.headers["Cache-Control"] == "no-store"
    return await response.json()


async def test_browsing_is_local_bounded_and_revocable(tmp_path):
    async with workspace(tmp_path) as (project, grants, client):
        other = tmp_path / "outside"
        other.mkdir()
        private = other / "private.txt"
        await asyncio.to_thread(private.write_text, "private")
        text = project / "note + 水.md"
        await asyncio.to_thread(text.write_text, "hello 🌿")
        await asyncio.to_thread((project / ".env").write_text, "token")
        (project / "link").symlink_to(other, target_is_directory=True)
        (project / "leak").symlink_to(private)
        os.mkfifo(project / "pipe")
        for headers in (
            {},
            {"Sec-Fetch-Site": "cross-site"},
            {**LOCAL, "Origin": "https://outside.invalid"},
        ):
            response = await client.get(
                "/v1/workspace/fs/list", params={"path": str(project)}, headers=headers
            )
            assert response.status == 403
        for path in (
            private,
            project / ".." / "outside/private.txt",
            project / "link/private.txt",
            project / "leak",
            project / ".env",
            project / "pipe",
        ):
            denied = await read(
                client, "fs/read-text", path, status=403, session_id="invented"
            )
            assert "private" not in str(denied)
        project.chmod(0o555)
        try:
            rows = (await read(client, "fs/list", project))["entries"]
            assert [row["name"] for row in rows] == [text.name]
            assert (await read(client, "fs/read-text", text))["text"] == "hello 🌿"
            assert (await read(client, "fs/stat", text))["stamp"]
            assert (await read(client, "fs/git-root", text))["root"] is None
            assert await read(client, "git/status", project) is None
        finally:
            project.chmod(0o755)
        grants.grant_folder(other, operations=["find_metadata"])
        await read(client, "fs/list", other, status=403)
        grants.grant_folder(other, operations=["read_content"])
        assert {r["root"] for r in (await read(client, "projects"))["repos"]} == {
            str(project),
            str(other),
        }
        assert (await read(client, "fs/read-text", private))["text"] == "private"
        moved = tmp_path / "moved"
        other.rename(moved)
        other.symlink_to(moved, target_is_directory=True)
        await read(client, "fs/read-text", moved / "private.txt", status=403)
        await read(client, "fs/read-text", private, status=403)
        other.unlink()
        moved.rename(other)
        grants.revoke_folder(other)
        await read(client, "fs/read-text", private, status=403)
        project.rename(tmp_path / "gone")
        await read(client, "fs/list", project, status=404)


def git(project, *args, check=True):
    return subprocess.run(
        [
            "git",
            "-c",
            "user.email=fixture@example.invalid",
            "-c",
            "user.name=Fixture",
            *args,
        ],
        cwd=project,
        env={
            "PATH": os.defpath,
            "GIT_CONFIG_NOSYSTEM": "1",
            "HOME": str(project.parent),
        },
        capture_output=True,
        text=True,
        check=check,
        timeout=8,
    ).stdout.strip()


def init_repo(project):
    git(project, "init", "-b", "main")
    tracked = project / "résumé + v1.txt"
    tracked.write_text("start\n")
    git(project, "add", ".")
    git(project, "commit", "-m", "fixture")
    return tracked


async def test_review_reads_real_index_worktree_history_and_conflicts(tmp_path):
    async with workspace(tmp_path) as (project, _, client):
        tracked = await asyncio.to_thread(init_repo, project)
        first = await asyncio.to_thread(git, project, "rev-parse", "HEAD")
        await asyncio.to_thread(git, project, "switch", "-c", "topic")
        await asyncio.to_thread(tracked.write_text, "committed\n")
        await asyncio.to_thread(git, project, "commit", "-am", "topic")
        await asyncio.to_thread(tracked.write_text, "staged\n")
        await asyncio.to_thread(git, project, "add", ".")
        await asyncio.to_thread(tracked.write_text, "working\n")
        await asyncio.to_thread((project / "new.txt").write_text, "fresh\n")
        before = await asyncio.to_thread((project / ".git/index").read_bytes)
        assert (await read(client, "fs/git-root", tracked))["root"] == str(project)
        assert await read(client, "fs/default-cwd") == {
            "cwd": str(project),
            "branch": "topic",
        }
        status = await read(client, "git/status", project)
        assert status["branch"] == "topic" and status["defaultBranch"] == "main"
        assert (
            status["changed"],
            status["staged"],
            status["unstaged"],
            status["untracked"],
        ) == (2, 1, 1, 1)
        assert (status["added"], status["removed"]) == (1, 1)
        assert (await read(client, "git/worktrees", project))["worktrees"][0][
            "path"
        ] == str(project)
        for route in ("branches", "base-branches"):
            branches = (await read(client, "git/" + route, project))["branches"]
            assert {b["name"] for b in branches} == {"main", "topic"}
        head = await read(client, "git/review/rev-parse", project, ref="HEAD")
        assert head["sha"] == await asyncio.to_thread(git, project, "rev-parse", "HEAD")
        files = (await read(client, "git/review/list", project, scope="uncommitted"))[
            "files"
        ]
        assert {(row["path"], row["staged"]) for row in files} == {
            (tracked.name, True),
            (tracked.name, False),
            ("new.txt", False),
        }
        for staged, added in (("true", "+staged"), ("false", "+working")):
            diff = await read(
                client,
                "git/review/diff",
                project,
                scope="uncommitted",
                file=tracked.name,
                staged=staged,
            )
            assert added in diff["diff"]
        for scope, options in (("branch", {}), ("lastTurn", {"base": first})):
            result = await read(
                client, "git/review/list", project, scope=scope, **options
            )
            assert result["base"] == first
            assert ("new.txt" in {item["path"] for item in result["files"]}) == (
                scope == "lastTurn"
            )
            diff = await read(
                client,
                "git/review/diff",
                project,
                scope=scope,
                file=tracked.name,
                **options,
            )
            expected = "+committed" if scope == "branch" else "+working"
            assert "-start" in diff["diff"] and expected in diff["diff"]
        assert (
            "+fresh"
            in (await read(client, "git/file-diff", project, file="new.txt"))["diff"]
        )
        assert before == await asyncio.to_thread((project / ".git/index").read_bytes)
        await asyncio.to_thread(git, project, "commit", "-am", "work")
        await asyncio.to_thread(git, project, "switch", "main")
        await asyncio.to_thread(tracked.write_text, "main\n")
        await asyncio.to_thread(git, project, "commit", "-am", "other")
        await asyncio.to_thread(git, project, "merge", "topic", check=False)
        assert (await read(client, "git/status", project))["conflicted"] == 1
        files = (await read(client, "git/review/list", project, scope="uncommitted"))[
            "files"
        ]
        assert files[0]["status"] == "U"
        diff = await read(
            client, "git/review/diff", project, scope="uncommitted", file=tracked.name
        )
        assert "<<<<<<<" in diff["diff"]


async def test_git_does_not_execute_repo_code_or_accept_arbitrary_refs_and_paths(
    tmp_path,
):
    async with workspace(tmp_path) as (project, _, client):
        tracked = await asyncio.to_thread(init_repo, project)
        marker = tmp_path / "executed"
        await asyncio.to_thread(
            (project / ".gitattributes").write_text, "*.txt filter=custom diff=custom\n"
        )
        for key in ("filter.custom.clean", "diff.custom.command", "core.fsmonitor"):
            await asyncio.to_thread(
                git, project, "config", key, f"touch '{marker}'; cat"
            )
        await asyncio.to_thread(tracked.write_text, "different\n")
        assert (await read(client, "git/status", project))["changed"] == 2
        assert (
            "+different"
            in (await read(client, "git/file-diff", project, file=tracked.name))["diff"]
        )
        assert not marker.exists()
        for name in ("../other", "/etc/passwd", ".git/config", ".env"):
            await read(client, "git/file-diff", project, file=name, status=403)
        for ref in ("--help", "HEAD:.git/config", "../HEAD"):
            await read(client, "git/review/rev-parse", project, ref=ref, status=400)
        await read(client, "git/status", tmp_path, status=403)
        response = await client.post("/v1/workspace/git/review/revert", headers=LOCAL)
        assert response.status in (404, 405)


async def test_requests_require_gateway_authority_and_local_owner(tmp_path):
    auth = GatewayAuthPolicy(
        tokens={"observer-token": "owner:lan", "owner-token": "owner:loopback"}
    )
    async with workspace(tmp_path, auth=auth) as (_, _, client):
        route = "/v1/workspace/projects"
        assert (await client.get(route, headers=LOCAL)).status == 401
        for token, status in (("observer-token", 403), ("owner-token", 200)):
            response = await client.get(
                route, headers={**LOCAL, "Authorization": f"Bearer {token}"}
            )
            assert response.status == status


async def test_worktrees_must_be_individually_authorized_and_revocation_takes_effect(
    tmp_path,
):
    async with workspace(tmp_path) as (project, grants, client):
        await asyncio.to_thread(init_repo, project)
        linked = tmp_path / "linked 🚲"
        await asyncio.to_thread(
            git, project, "worktree", "add", "-b", "feature", str(linked)
        )
        await asyncio.to_thread(git, project, "worktree", "lock", str(linked))
        assert len((await read(client, "git/worktrees", project))["worktrees"]) == 1
        await read(client, "git/status", linked, status=403)
        grants.grant_folder(linked, operations=["read_content"])
        assert (await read(client, "git/status", linked))["branch"] == "feature"
        trees = (await read(client, "git/worktrees", project))["worktrees"]
        assert trees[1] == {
            "branch": "feature",
            "detached": False,
            "isMain": False,
            "locked": True,
            "path": str(linked),
        }
        assert (await read(client, "git/worktrees", linked))["worktrees"] == trees
        grants.revoke_folder(linked)
        assert len((await read(client, "git/worktrees", project))["worktrees"]) == 1
        await read(client, "git/status", linked, status=403)


async def test_unborn_detached_and_tracking_branches(tmp_path):
    async with workspace(tmp_path) as (project, _, client):
        await asyncio.to_thread(git, project, "init", "-b", "main")
        assert (await read(client, "git/review/rev-parse", project, ref="HEAD"))[
            "sha"
        ] is None
        tracked = project / "example"
        await asyncio.to_thread(tracked.write_text, "a\n")
        await asyncio.to_thread(git, project, "add", ".")
        assert (await read(client, "git/status", project))["added"] == 1
        await asyncio.to_thread(git, project, "commit", "-m", "one")
        await asyncio.to_thread(git, project, "branch", "topic")
        await asyncio.to_thread(git, project, "switch", "topic")
        await asyncio.to_thread(git, project, "branch", "--set-upstream-to=main")
        await asyncio.to_thread(tracked.write_text, "b\n")
        await asyncio.to_thread(git, project, "commit", "-am", "two")
        assert (await read(client, "git/status", project))["ahead"] == 1
        await asyncio.to_thread(git, project, "switch", "--detach")
        status = await read(client, "git/status", project)
        assert status["branch"] is None and status["detached"]
        await read(client, "git/review/list", project, scope="lastTurn", status=409)


async def test_previews_handle_limits_binary_and_restricted_metadata(tmp_path):
    async with workspace(tmp_path) as (project, _, client):
        image = project / "pixel.png"
        await asyncio.to_thread(image.write_bytes, b"\x89PNG\r\n\x1a\n\x00")
        assert (await read(client, "fs/read-data-url", image))["dataUrl"].startswith(
            "data:image/png;base64,"
        )
        assert (await read(client, "fs/read-text", image))["binary"]
        large = project / "long"
        await asyncio.to_thread(large.write_text, "a" * 600000)
        preview = await read(client, "fs/read-text", large)
        assert preview["truncated"] and len(preview["text"]) <= 512 * 1024
        await read(client, "fs/read-data-url", large, status=400)
        await read(client, "fs/list", large, status=400)
        await read(client, "fs/read-text", project / ".git/config", status=403)
        await read(client, "fs/stat", project / "gone", status=404)


async def test_preview_diff_supports_absolute_file_paths_without_matching_a_subtree(
    tmp_path,
):
    async with workspace(tmp_path) as (project, _, client):
        tracked = await asyncio.to_thread(init_repo, project)
        hidden = project / "removed" / ".env"
        hidden.parent.mkdir()
        await asyncio.to_thread(hidden.write_text, "not for preview\n")
        await asyncio.to_thread(git, project, "add", "removed")
        await asyncio.to_thread(git, project, "commit", "-m", "old folder")
        hidden.unlink()
        hidden.parent.rmdir()
        await asyncio.to_thread(tracked.write_text, "changed\n")
        preview = await read(client, "git/file-diff", project, file=str(tracked))
        assert "+changed" in preview["diff"]
        await read(client, "git/file-diff", project, file="removed", status=403)
        await read(client, "git/file-diff", project, file="removed/.env", status=403)
        await asyncio.to_thread(hidden.parent.write_text, "replacement\n")
        await asyncio.to_thread(git, project, "add", "removed")
        await read(client, "git/file-diff", project, file="removed", status=403)
        await read(
            client, "git/file-diff", project, file=str(tmp_path / "outside"), status=403
        )
