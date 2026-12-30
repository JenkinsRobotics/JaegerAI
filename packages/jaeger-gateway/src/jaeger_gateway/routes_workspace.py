"""Owner-local, read-only workbench filesystem and Git routes."""

from __future__ import annotations

import asyncio
import base64
import errno
import logging
import os
import stat
from collections.abc import Iterator, Mapping
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any

from aiohttp import web

from .authorized_tasks import AuthorizedTaskEngine
from .routes_helpers import owner_local_only
from .tool_workspace import ToolWorkspace
from .workspace_git import GitReviewError, git_response

logger = logging.getLogger(__name__)

_TEXT_LIMIT = 512 * 1024
_IMAGE_LIMIT = 4 * 1024 * 1024
_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
_ROUTES = (
    "projects",
    "fs/default-cwd",
    "fs/list",
    "fs/stat",
    "fs/git-root",
    "fs/read-text",
    "fs/read-data-url",
    "git/status",
    "git/worktrees",
    "git/branches",
    "git/base-branches",
    "git/file-diff",
    "git/review/list",
    "git/review/diff",
    "git/review/rev-parse",
    "lsp/diagnostics",
)


def _roots(
    workspace: ToolWorkspace | None,
    engine: AuthorizedTaskEngine | None,
    store: Any = None,
) -> tuple[Path, ...]:
    roots = [workspace.root] if workspace else []
    if engine is not None:
        grants = engine.grants.list_folder_grants(resolve_roots=False)
        roots.extend(
            Path(row.root) for row in grants if "read_content" in row.operations
        )
    if store is not None:
        try:
            from .projects_repo import ProjectsRepository

            for proj in ProjectsRepository(store).list_projects():
                rp = str(proj.get("root_path") or "").strip()
                if rp:
                    roots.append(Path(rp).expanduser())
        except Exception:  # noqa: BLE001
            logger.debug("Could not load ProjectsRepository roots for workspace routes", exc_info=True)
        if callable(getattr(store, "list_sessions", None)):
            try:
                for sess in store.list_sessions(limit=100) or ():
                    sw = str(sess.get("workspace") or "").strip()
                    if sw:
                        roots.append(Path(sw).expanduser())
            except Exception:  # noqa: BLE001
                logger.debug("Could not load session workspace roots for workspace routes", exc_info=True)
    home = Path.home().resolve()
    return tuple(
        dict.fromkeys(
            root.resolve(strict=False)
            for root in roots
            if root.is_absolute()
            and root.resolve(strict=False) != root.resolve(strict=False).parent
            and root.resolve(strict=False) != home
            and ".." not in root.parts
            and ".git" not in (part.casefold() for part in root.parts)
            and _visible(root.relative_to(home) if root.resolve(strict=False).is_relative_to(home) else Path(root.name))
        )
    )


def _visible(path: Path) -> bool:
    """Apply the same restrictions to filesystem reads and Git review paths."""
    for item in path.parts:
        name = item.casefold()
        if name in {
            "..",
            ".git",
            ".jaeger",
            ".ssh",
            ".aws",
            ".kube",
            ".gnupg",
            ".netrc",
            ".npmrc",
            ".pypirc",
            ".git-credentials",
            "id_rsa",
            "id_ed25519",
            "credentials.json",
        }:
            return False
        if name.startswith(".env") or name.endswith((".pem", ".key", ".p12", ".pfx")):
            return False
    return True


def _allowed_target(target: Path, roots: tuple[Path, ...]) -> Path:
    for root in roots:
        if target.is_relative_to(root) and _visible(target.relative_to(root)):
            return root
    raise PermissionError


def workbench_project(
    workspace: ToolWorkspace | None,
    path: str,
    *,
    extra_roots: tuple[Path, ...] = (),
) -> str:
    """Bind a tool session only inside its configured root or managed worktree roots. Read grants are browse-only."""
    target = Path(path)
    try:
        base_roots = _roots(workspace, None)
        home = Path.home().resolve()
        valid_extra = tuple(
            r.resolve()
            for r in extra_roots
            if r and r.is_absolute() and r.resolve() != r.resolve().parent and r.resolve() != home
        )
        _allowed_target(target, tuple(dict.fromkeys((*base_roots, *valid_extra))))
        if os.name == "posix":
            with _open_target(target) as (_, info):
                if not stat.S_ISDIR(info.st_mode):
                    raise NotADirectoryError
        elif not target.is_dir() or target.resolve(strict=True) != target:
            raise NotADirectoryError
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError("Choose an available folder inside the configured workspace. Read-only grants are for browsing.") from exc
    return str(target)


@contextmanager
def _open_target(target: Path) -> Iterator[tuple[int, os.stat_result]]:
    """Pin every ancestor, including the grant root. Never follow a link or wait on a FIFO."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with ExitStack() as stack:
        fd = None
        for part in target.parts:
            fd = os.open(part, flags, dir_fd=fd)
            stack.callback(os.close, fd)
        if fd is None:
            raise PermissionError
        info = os.fstat(fd)
        if not stat.S_ISDIR(info.st_mode) and not (
            stat.S_ISREG(info.st_mode) and info.st_nlink == 1
        ):
            raise PermissionError
        yield fd, info


def _list_directory(fd: int, path: Path) -> dict[str, Any]:
    entries = []
    with os.scandir(fd) as children:
        for index, entry in enumerate(children):
            if index >= 5000:
                raise OverflowError
            if not _visible(Path(entry.name)):
                continue
            directory = entry.is_dir(follow_symlinks=False)
            if directory or (
                entry.is_file(follow_symlinks=False)
                and entry.stat(follow_symlinks=False).st_nlink == 1
            ):
                entries.append(
                    {
                        "name": entry.name,
                        "isDirectory": directory,
                        "path": str(path / entry.name),
                    }
                )
    entries.sort(key=lambda row: (not row["isDirectory"], row["name"].casefold()))
    return {"entries": entries}


def _read_file(
    fd: int, path: Path, info: os.stat_result, image: bool
) -> dict[str, Any]:
    if not stat.S_ISREG(info.st_mode):
        raise IsADirectoryError
    limit = _IMAGE_LIMIT if image else _TEXT_LIMIT
    with os.fdopen(fd, "rb", closefd=False) as stream:
        data = stream.read(limit + 1)
    if image:
        if len(data) > limit:
            raise OverflowError
        for magic, mime in (
            (b"\x89PNG\r\n\x1a\n", "png"),
            (b"\xff\xd8\xff", "jpeg"),
            (b"GIF87a", "gif"),
            (b"GIF89a", "gif"),
        ):
            if data.startswith(magic):
                return {
                    "dataUrl": f"data:image/{mime};base64,"
                    + base64.b64encode(data).decode("ascii")
                }
        raise ValueError("Only PNG, JPEG and GIF files support image preview.")
    binary = b"\x00" in data
    return {
        "path": str(path),
        "byteSize": info.st_size,
        "truncated": len(data) > limit,
        "binary": binary,
        "text": "" if binary else data[:limit].decode("utf-8", errors="replace"),
    }


def _checkout(path: Path, root: Path) -> Path | None:
    while path.is_relative_to(root):
        marker = path / ".git"
        if marker.is_symlink():
            raise PermissionError
        if marker.is_dir() or marker.is_file():
            return path
        path = path.parent
    return None


def _payload(
    route: str,
    query: Mapping[str, str],
    workspace: ToolWorkspace | None,
    engine: AuthorizedTaskEngine | None,
    store: Any = None,
) -> Any:
    roots = _roots(workspace, engine, store=store)
    if route == "projects":
        return {
            "scan_enabled": True,
            "repos": [{"root": str(p), "label": p.name} for p in roots if p.is_dir()],
        }
    if route == "fs/default-cwd":
        if not workspace:
            raise FileNotFoundError
        target = workspace.root
    else:
        value = query.get("path", "")
        if not value or "\x00" in value:
            raise ValueError("Select a project path.")
        target = Path(value)
    root = _allowed_target(target, roots)
    with _open_target(target) as (fd, info):
        if route == "fs/list":
            return _list_directory(fd, target)
        if route == "fs/stat":
            return {
                "path": str(target),
                "stamp": f"{info.st_ino}:{info.st_size}:{info.st_mtime_ns}",
                "mtimeMs": info.st_mtime_ns // 1_000_000,
                "size": info.st_size,
            }
        if route in ("fs/read-text", "fs/read-data-url"):
            return _read_file(fd, target, info, route == "fs/read-data-url")
        if route == "lsp/diagnostics":
            if stat.S_ISDIR(info.st_mode):
                raise IsADirectoryError
            from jaeger_lsp.diagnostics import check_file_diagnostics

            return check_file_diagnostics(target, timeout_s=4.0).to_dict()
        directory = stat.S_ISDIR(info.st_mode)
        if not directory and route != "fs/git-root":
            raise NotADirectoryError
        repo = _checkout(target if directory else target.parent, root)
        if route == "fs/git-root":
            return {"root": str(repo) if repo else None}
        if route == "fs/default-cwd":
            try:
                branch = (
                    git_response(repo, roots, "branch", query, _visible)
                    if repo
                    else None
                )
            except GitReviewError as error:
                return {"cwd": str(target), "branch": "", "branchError": str(error)}
            return {"cwd": str(target), "branch": branch or ""}
        if not repo:
            if route == "git/status":
                return None
            if route == "git/review/rev-parse":
                return {"sha": None}
            raise GitReviewError("The selected project has no Git checkout.")
        return git_response(repo, roots, route.removeprefix("git/"), query, _visible)


def _error(message: str, status: int) -> web.Response:
    return web.json_response({"error": message}, headers=_HEADERS, status=status)


def register_workspace_routes(
    app: web.Application,
    workspace: ToolWorkspace | None,
    engine: AuthorizedTaskEngine | None,
    *,
    store: Any = None,
) -> None:
    slots = asyncio.Semaphore(2)

    async def workspace_read(request: web.Request) -> web.Response:
        origin = request.headers.get("Origin")
        if (
            not owner_local_only(request)
            or request.headers.get("Sec-Fetch-Site") != "same-origin"
            or request.url.host not in {"127.0.0.1", "localhost", "::1"}
            or (origin is not None and origin != f"{request.scheme}://{request.host}")
        ):
            return _error("Open the workspace from the owner’s local WebUI.", 403)
        route = request.path.removeprefix("/v1/workspace/")
        try:
            active_store = store or request.app.get("store")
            async with slots:
                result = await asyncio.to_thread(
                    _payload, route, dict(request.query), workspace, engine, active_store
                )
            return web.json_response(result, headers=_HEADERS)
        except GitReviewError as error:
            return _error(str(error), 409)
        except ValueError as error:
            return _error(str(error), 400)
        except OverflowError:
            return _error("This selection exceeds the workbench preview limit.", 413)
        except (IsADirectoryError, NotADirectoryError):
            return _error("Select the correct type of file or folder.", 400)
        except FileNotFoundError:
            return _error(
                "The selected file or project has moved or is unavailable.", 404
            )
        except OSError as error:
            if isinstance(error, PermissionError) or error.errno in {
                errno.ELOOP,
                errno.ENXIO,
            }:
                return _error(
                    "Choose an authorized project path without links or restricted files.",
                    403,
                )
            return _error("The Gateway could not read this project.", 503)

    for route in _ROUTES:
        app.router.add_get("/v1/workspace/" + route, workspace_read)
