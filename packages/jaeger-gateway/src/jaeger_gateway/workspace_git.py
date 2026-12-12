"""Read-only local Git inspection for the workbench. No repository-provided commands."""

from __future__ import annotations

import configparser
import os
import re
import selectors
import stat
import subprocess
import tempfile
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

_LIMIT = 2 * 1024 * 1024
_DIFF = (
    "diff",
    "--no-ext-diff",
    "--no-textconv",
    "--no-renames",
    "--ignore-submodules=all",
)
_CONFLICTS = {"DD", "AU", "UD", "UA", "DU", "AA", "UU"}
_SHA = re.compile("[0-9a-f]{40}")


class GitReviewError(Exception):
    """Explain a Git state without returning command output or private paths."""


def _metadata(path: Path, limit: int = 4096) -> str:
    if path.resolve() != path or not path.is_file():
        raise PermissionError
    with path.open("rb") as stream:
        value = stream.read(limit + 1)
    if len(value) > limit:
        raise OverflowError
    return value.decode("utf-8", errors="replace").strip()


def _authorized(path: Path, roots: tuple[Path, ...]) -> bool:
    return any(path.is_relative_to(root) for root in roots) and path.resolve() == path


def _layout(repo: Path, roots: tuple[Path, ...]) -> tuple[Path, Path]:
    """A linked checkout must refer back to a separately authorized main checkout."""
    marker = repo / ".git"
    if marker.is_dir() and marker.resolve() == marker:
        return marker, marker
    prefix, _, value = _metadata(marker).partition(": ")
    current = Path(value)
    common = current.parent.parent
    if (
        prefix != "gitdir"
        or current.parent.name != "worktrees"
        or common.name != ".git"
        or not _authorized(current, roots)
        or _metadata(current / "gitdir") != str(marker)
    ):
        raise GitReviewError(
            "Authorize both the main checkout and its linked worktree before reviewing this project."
        )
    return common, current


def _isolated_git(temp: Path, common: Path, current: Path) -> None:
    """Git's local config can name filters, hooks, includes and external programs.
    Expose just the object database, references and active index to a new gitdir.
    """
    if (common / "objects/info/alternates").exists():
        raise GitReviewError(
            "Repositories with alternate object stores cannot be reviewed locally."
        )
    for source in (
        common / "objects",
        common / "refs",
        common / "packed-refs",
        current / "index",
    ):
        if source.is_symlink() or source.resolve() != source:
            raise PermissionError
        if source.exists():
            if not (source.is_file() or source.is_dir()):
                raise PermissionError
            (temp / source.name).symlink_to(source)
    head = _metadata(current / "HEAD")
    if not (_SHA.fullmatch(head) or head.startswith("ref: refs/heads/")):
        raise GitReviewError("The checkout does not have a supported Git HEAD.")
    (temp / "HEAD").write_text(head + "\n", encoding="utf-8")


def _output(process: subprocess.Popen[bytes], deadline: float) -> bytes:
    """Bound both elapsed time and bytes before decoding Git output."""
    data = bytearray()
    assert process.stdout is not None
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        while time.monotonic() < deadline:
            if not selector.select(deadline - time.monotonic()):
                break
            chunk = os.read(process.stdout.fileno(), 65536)
            if not chunk:
                process.wait(timeout=max(0.01, deadline - time.monotonic()))
                return bytes(data)
            data.extend(chunk)
            if len(data) > _LIMIT:
                raise OverflowError
    raise subprocess.TimeoutExpired("git", 5)


class _Checkout:
    def __init__(
        self,
        repo: Path,
        roots: tuple[Path, ...],
        temp: Path,
        visible: Callable[[Path], bool],
    ):
        self.repo = repo
        self.roots = roots
        self.visible = visible
        self.deadline = time.monotonic() + 5
        self.common, current = _layout(repo, roots)
        _isolated_git(temp, self.common, current)
        self.env = {
            "PATH": os.defpath,
            "HOME": str(temp),
            "GIT_DIR": str(temp),
            "GIT_WORK_TREE": str(repo),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_ATTR_NOSYSTEM": "1",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_NO_REPLACE_OBJECTS": "1",
            "GIT_LITERAL_PATHSPECS": "1",
            "GIT_ALLOW_PROTOCOL": "",
            "GIT_TERMINAL_PROMPT": "0",
        }

    def run(self, *args: str, allowed: tuple[int, ...] = (0,)) -> str:
        command = [
            "git",
            "--no-pager",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "core.precomposeUnicode=true",
            "-c",
            "core.quotePath=false",
            *args,
        ]
        try:
            with subprocess.Popen(
                command,
                cwd=self.repo,
                env=self.env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            ) as process:
                try:
                    result = _output(process, self.deadline)
                finally:
                    if process.poll() is None:
                        process.kill()
        except FileNotFoundError as error:
            raise GitReviewError(
                "Git or the selected checkout is unavailable."
            ) from error
        except subprocess.TimeoutExpired as error:
            raise GitReviewError(
                "Git inspection exceeded five seconds. Retry with a smaller checkout."
            ) from error
        if process.returncode not in allowed:
            raise GitReviewError(
                "Git could not read this checkout or revision. Refresh the project and retry."
            )
        return result.decode("utf-8", errors="replace")

    def refs(self) -> tuple[list[str], list[str], str | None]:
        lines = self.run(
            "for-each-ref",
            "--format=%(refname)%09%(symref)",
            "refs/heads",
            "refs/remotes",
        )
        local, remote, default = [], [], None
        for row in lines.splitlines():
            ref, _, target = row.partition("\t")
            if ref == "refs/remotes/origin/HEAD":
                default = target.removeprefix("refs/remotes/origin/")
            elif ref.startswith("refs/heads/"):
                local.append(ref.removeprefix("refs/heads/"))
            elif not target:
                remote.append(ref.removeprefix("refs/remotes/"))
        if not default:
            default = next(
                (
                    name
                    for name in ("main", "master", "trunk")
                    if name in local or "origin/" + name in remote
                ),
                None,
            )
        return local, remote, default

    def branch(self) -> str | None:
        return (
            self.run(
                "symbolic-ref", "--quiet", "--short", "HEAD", allowed=(0, 1)
            ).strip()
            or None
        )

    def revision(self, ref: str) -> str | None:
        if ref != "HEAD" and not _SHA.fullmatch(ref):
            local, remote, _ = self.refs()
            if ref not in local + remote:
                raise ValueError(
                    "Choose HEAD, an existing branch or a full commit hash."
                )
            ref = ("refs/heads/" if ref in local else "refs/remotes/") + ref
        return (
            self.run(
                "rev-parse",
                "--verify",
                "--quiet",
                "--end-of-options",
                ref + "^{commit}",
                allowed=(0, 1),
            ).strip()
            or None
        )

    def worktrees(self) -> list[dict[str, Any]]:
        locations = [self.common]
        linked = self.common / "worktrees"
        if linked.is_dir() and not linked.is_symlink():
            for location in linked.iterdir():
                if len(locations) > 256:
                    raise OverflowError
                if location.is_dir() and not location.is_symlink():
                    locations.append(location)
        rows = []
        for location in locations:
            main = location == self.common
            path = (
                self.common.parent
                if main
                else Path(_metadata(location / "gitdir")).parent
            )
            if not _authorized(path, self.roots) or not path.is_dir():
                continue
            if not main and _metadata(path / ".git") != "gitdir: " + str(location):
                continue
            head = _metadata(location / "HEAD")
            branch = (
                head.removeprefix("ref: refs/heads/")
                if head.startswith("ref: refs/heads/")
                else None
            )
            rows.append(
                {
                    "path": str(path),
                    "branch": branch,
                    "isMain": main,
                    "detached": branch is None,
                    "locked": (location / "locked").is_file(),
                }
            )
        return rows

    def branches(self, bases: bool) -> list[dict[str, Any]]:
        local, remote, default = self.refs()
        checked = {
            row["branch"]: row["path"] for row in self.worktrees() if row["branch"]
        }
        rows = []
        for is_remote, names in ((False, local), (True, remote)):
            for ref in names:
                name = ref.partition("/")[2] if is_remote and not bases else ref
                if is_remote and not bases and name in local:
                    continue
                row = {
                    "name": name,
                    "isRemote": is_remote,
                    "isDefault": ref
                    == ("origin/" + str(default) if is_remote else default),
                }
                if not bases:
                    row.update(
                        checkedOut=name in checked, worktreePath=checked.get(name)
                    )
                rows.append(row)
        return rows

    def tracking(self, branch: str | None) -> tuple[int, int]:
        # Parse only the upstream names as inert data. Never let Git load this configuration.
        config = self.common / "config"
        if not branch or not config.exists():
            return 0, 0
        parser = configparser.RawConfigParser(strict=False, allow_no_value=True)
        try:
            parser.read_string(_metadata(config, 256 * 1024))
        except configparser.Error:
            return 0, 0
        section = f'branch "{branch}"'
        remote = parser.get(section, "remote", fallback=None)
        merge = parser.get(section, "merge", fallback=None)
        if not remote or not merge or not merge.startswith("refs/heads/"):
            return 0, 0
        name = merge.removeprefix("refs/heads/")
        ref = name if remote == "." else remote + "/" + name
        local, remotes, _ = self.refs()
        if ref not in (local if remote == "." else remotes):
            return 0, 0
        upstream = ("refs/heads/" if remote == "." else "refs/remotes/") + ref
        left, right = self.run(
            "rev-list", "--left-right", "--count", "HEAD..." + upstream, "--"
        ).split()
        return int(left), int(right)

    def changes(self) -> dict[str, str]:
        output = self.run(
            "status",
            "--porcelain=v1",
            "-z",
            "--no-renames",
            "--ignore-submodules=all",
            "--untracked-files=all",
        )
        return {
            row[3:]: row[:2]
            for row in output.split("\x00")
            if row and self.visible(Path(row[3:]))
        }

    def counts(self, *args: str) -> dict[str, tuple[int, int]]:
        result = {}
        for row in self.run(*_DIFF, "--numstat", "-z", *args, "--").split("\x00"):
            if row:
                added, removed, path = row.split("\t", 2)
                if self.visible(Path(path)):
                    result[path] = (
                        int(added) if added.isdigit() else 0,
                        int(removed) if removed.isdigit() else 0,
                    )
        return result

    def status(self) -> dict[str, Any]:
        branch = self.branch()
        ahead, behind = self.tracking(branch)
        files = []
        for path, code in self.changes().items():
            normal = code not in _CONFLICTS and code != "??"
            files.append(
                {
                    "path": path,
                    "staged": normal and code[0] != " ",
                    "unstaged": normal and code[1] != " ",
                    "conflicted": code in _CONFLICTS,
                    "untracked": code == "??",
                }
            )
        totals = {
            key: sum(row[key] for row in files)
            for key in ("staged", "unstaged", "conflicted", "untracked")
        }
        counts = (
            self.counts("HEAD") if self.revision("HEAD") else self.counts("--cached")
        )
        return {
            "branch": branch,
            "defaultBranch": self.refs()[2],
            "detached": branch is None,
            "ahead": ahead,
            "behind": behind,
            **totals,
            "changed": len(files),
            "files": files[:500],
            "added": sum(n for n, _ in counts.values()),
            "removed": sum(n for _, n in counts.values()),
        }

    def base(self, query: Mapping[str, str]) -> str | None:
        scope, base = query.get("scope", "uncommitted"), query.get("base", "")
        if scope == "uncommitted":
            return None
        if scope == "lastTurn":
            if not base or not _SHA.fullmatch(base) or not self.revision(base):
                raise GitReviewError(
                    "The turn has no valid starting commit. Choose uncommitted changes."
                )
            return base
        if scope != "branch":
            raise ValueError("Select a supported review scope.")
        local, remote, default = self.refs()
        if not base and default:
            base = "origin/" + default if "origin/" + default in remote else default
        if base not in local + remote:
            raise GitReviewError("There is no branch baseline for this checkout.")
        return self.run("merge-base", "HEAD", self.revision(base) or "").strip()

    def review(self, base: str | None, branch: bool) -> list[dict[str, Any]]:
        files = []

        def add(
            path: str, code: str, staged: bool, counts: dict[str, tuple[int, int]]
        ) -> None:
            added, removed = counts.get(path, (0, 0))
            files.append(
                {
                    "path": path,
                    "status": code,
                    "staged": staged,
                    "added": added,
                    "removed": removed,
                }
            )

        changes = {} if branch else self.changes()
        if base:
            if branch:
                base += "..HEAD"
            counts = self.counts(base)
            output = self.run(*_DIFF, "--name-status", "-z", base, "--").split("\x00")
            for code, path in zip(output[::2], output[1::2]):
                if self.visible(Path(path)):
                    add(path, code, False, counts)
        else:
            staged, unstaged = self.counts("--cached"), self.counts()
            for path, code in changes.items():
                if code in _CONFLICTS:
                    add(path, "U", False, unstaged)
                elif code != "??":
                    if code[0] != " ":
                        add(path, code[0], True, staged)
                    if code[1] != " ":
                        add(path, code[1], False, unstaged)
        for path, code in changes.items():
            if code == "??":
                add(path, "?", False, {})
        return files

    def diff(self, query: Mapping[str, str], combined: bool) -> str:
        name = query.get("file", "")
        # File previews send absolute paths, whereas the review pane uses relative paths.
        path = Path(name)
        if path.is_relative_to(self.repo):
            path = path.relative_to(self.repo)
        name = path.as_posix()
        if (
            "\x00" in name
            or path.is_absolute()
            or not self.visible(path)
            or path == Path(".")
        ):
            raise PermissionError
        target = self.repo / path
        if target.resolve() != target:
            raise PermissionError
        if target.exists():
            info = target.stat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise PermissionError
            if info.st_size > _LIMIT:
                raise OverflowError
        base = self.revision("HEAD") if combined else self.base(query)
        staged = not combined and query.get("staged") == "true"
        branch = not combined and query.get("scope") == "branch"
        if branch and base:
            base += "..HEAD"
        code = None if branch else self.changes().get(name)
        if not staged and code == "??":
            return self.run(
                *_DIFF, "--no-index", "--", os.devnull, name, allowed=(0, 1)
            )
        if combined and not base and code and code[0] != " ":
            staged = True
        revisions = [base] if base else ["--cached"] if staged else []
        if not revisions and code in _CONFLICTS:
            # Request a single index stage so Git emits a normal patch with path metadata.
            revisions = [
                {"DU": "--theirs", "UA": "--theirs", "DD": "--base"}.get(code, "--ours")
            ]
        # A literal pathspec can still match a former directory's entire subtree,
        # even when replaced by a regular file. Validate the exact patch in one call.
        result = self.run(*_DIFF, "--numstat", "--patch", "-z", *revisions, "--", name)
        if not result:
            return ""
        stats, separator, patch = result.partition("\x00\x00")
        if not separator or any(
            row.split("\t", 2)[-1] != name for row in stats.split("\x00")
        ):
            raise PermissionError
        return patch


def git_response(
    repo: Path,
    roots: tuple[Path, ...],
    route: str,
    query: Mapping[str, str],
    visible: Callable[[Path], bool],
) -> Any:
    with tempfile.TemporaryDirectory(prefix="jaeger-review-") as temp:
        git = _Checkout(repo, roots, Path(temp), visible)
        if route == "branch":
            return git.branch()
        if route == "status":
            return git.status()
        if route == "worktrees":
            return {"worktrees": git.worktrees()}
        if route in ("branches", "base-branches"):
            return {"branches": git.branches(route == "base-branches")}
        if route == "review/rev-parse":
            return {"sha": git.revision(query.get("ref", "HEAD"))}
        if route == "review/list":
            base = git.base(query)
            return {
                "base": base,
                "files": git.review(base, query.get("scope") == "branch"),
            }
        if route in ("file-diff", "review/diff"):
            return {"diff": git.diff(query, route == "file-diff")}
        raise ValueError("Unknown Git read operation.")
